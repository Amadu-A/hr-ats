# src/application/jobs.py
"""Исполнение сохранённых поручений и внешних эффектов с ограниченными повторными попытками."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from io import BytesIO
from zoneinfo import ZoneInfo

from application.integration_schema import REQUIRED_FIELDS, SECRET_FIELDS
from application.notifications import offer_fingerprint
from core.timing import timed
from domain.common import Actor, BusinessError


class JobService:
    """Вызывает адаптеры по UUID задания, а состояние и идемпотентность хранит в PostgreSQL."""

    def __init__(
        self,
        jobs,
        processing,
        recruitment,
        workflow,
        integrations,
        directory,
        documents,
        smtp,
        calendars,
        hh,
        asr,
        renderer,
        storage,
        oauth,
        cipher,
        uow,
        audit,
        config,
        clock,
        organization=None,
    ):
        """Получает все реализации в composition root; не создаёт клиентов внутри операций."""
        self.jobs, self.processing, self.recruitment, self.workflow = (
            jobs,
            processing,
            recruitment,
            workflow,
        )
        self.integrations, self.directory, self.documents, self.smtp = (
            integrations,
            directory,
            documents,
            smtp,
        )
        self.calendars, self.hh, self.asr, self.renderer = calendars, hh, asr, renderer
        self.storage, self.oauth, self.cipher, self.uow, self.audit = (
            storage,
            oauth,
            cipher,
            uow,
            audit,
        )
        self.config, self.clock, self.organization = config, clock, organization

    @timed("job_execute")
    def execute(self, job_id: str) -> None:
        """Захватывает lease; duplicate delivery не запускает второй экземпляр операции."""
        job = self.jobs.claim(
            job_id,
            self.config.job_lease_seconds
            if self.jobs.get(job_id)["kind"] != "asr"
            else self.config.asr_max_seconds + 600,
            self.config.job_max_attempts,
        )
        if not job:
            return
        handlers = {
            "onec_directory": self._sync_directory,
            "extract": self._extract,
            "asr": self._asr,
            "email": self._email,
            "calendar": self._calendar,
            "integration_check": self._check,
            "offer_export": self._offer_export,
            "approval_notice": self._approval_notice,
            "shift_notice": self._shift_notice,
            "hh_poll": self._hh_poll,
            "hh_message": self._hh_message,
            "hh_action": self._hh_action,
            "hh_chat": self._hh_chat,
            "embedding": self._embedding,
            "delete_file": self._delete_file,
        }
        try:
            if job["kind"] not in handlers:
                raise BusinessError("unknown_job", "Неизвестный тип задания.")
            result = handlers[job["kind"]](job) or {}
            self.jobs.finish(job_id, "succeeded", result)
        except BusinessError as error:
            if (
                error.code in ("dependency_unavailable", "external_http_429", "external_http_503")
                and job["kind"] in ("extract", "calendar", "embedding", "hh_poll", "hh_message")
                and job["attempts"] < self.config.job_max_attempts
            ):
                self.jobs.retry_later(job_id, 30 * job["attempts"], error.code)
            else:
                self.jobs.finish(job_id, "failed", error_code=error.code)
        except Exception:
            # Исключение адаптера может содержать credentials; технический код безопаснее raw traceback.
            self.jobs.finish(job_id, "failed", error_code="adapter_error")

    def _sync_directory(self, job):
        """Повторный запуск допускается только для ранее принятого полного источника."""
        config, _ = self.integrations.runtime("onec")
        if not config.get("directory_interval_hours"):
            return {"disabled": True}
        report = self.organization.run(Actor("", admin=True), automatic=True)
        return {"counts": report["counts"]}

    def token(self, slug: str) -> tuple[dict, dict]:
        """Обновляет OAuth токены под row lock, сохраняя стабильный refresh token."""
        with self.uow.transaction():
            self.integrations.repository.get(slug, lock=True)
            config, secrets = self.integrations.runtime(slug)
            if not config.get("enabled") or not secrets.get("access_token"):
                raise BusinessError(
                    "authorization_required", "Нужны включение интеграции и OAuth-авторизация.", 409
                )
            if datetime.fromisoformat(
                secrets.get("expires_at", "2000-01-01T00:00:00+00:00")
            ) <= self.clock() + timedelta(seconds=60):
                secrets.update(self.oauth.refresh(slug, config, secrets))
                self.integrations.repository.save(slug, config, self.cipher.encrypt(secrets))
            return config, secrets

    def _extract(self, job: dict) -> dict:
        """Сохраняет только предложения AI с источником, не меняя подтверждённую анкету."""
        document = self.jobs.document(job["payload"]["document_id"])
        if not document["active"]:
            raise BusinessError("document_inactive", "Документ удалён.")
        text = self.documents.text(document)
        purpose = "screening" if document["kind"] == "screening" else "resume"
        result = self.documents.extract(text, purpose)
        with self.uow.transaction():
            document = self.recruitment.private_document(document["id"], lock=True)
            if not document["active"]:
                raise BusinessError("document_inactive", "Черновик отменён.")
            values = {}
            if document["candidate_id"]:
                candidate = self.processing.candidate(document["candidate_id"], lock=True)
                if candidate["deleted_at"]:
                    raise BusinessError("candidate_erased", "Кандидат удалён.")
                if purpose == "resume":
                    suggestions = dict(candidate["ai_suggestions"])
                    suggestions.update(
                        {
                            item["field"]: {
                                "value": item["value"],
                                "quote": item["quote"],
                                "document_id": document["id"],
                                "ai": True,
                            }
                            for item in result["fields"]
                            if item["field"] not in candidate["confirmed_fields"]
                        }
                    )
                    values["ai_suggestions"] = suggestions
                else:
                    values.update(
                        screening={"groups": result, "document_id": document["id"], "ai": True},
                        screening_confirmed=False,
                        screening_checked_by_id=None,
                    )
            self.processing.update_extraction(document["id"], result, values)
        return {"document_id": document["id"], "needs_hr_review": True}

    def _asr(self, job: dict) -> dict:
        """Сохраняет транскрипт и неподтверждённые новые вопросы, исключая точные повторы."""
        document = self.jobs.document(job["payload"]["document_id"])
        if not document["active"] or not document["processing_basis"]:
            raise BusinessError("recording_basis", "Запись не разрешена к обработке.")
        if "questions_proposed" in document["extracted"]:
            return {
                "questions_proposed": document["extracted"]["questions_proposed"],
                "document_id": document["id"],
            }
        text = self.asr.transcribe(document)
        proposed = self.documents.extract(text, "questions")
        with self.uow.transaction():
            self.recruitment.vacancy(Actor("", admin=True), document["vacancy_id"], lock=True)
            current = self.jobs.document(document["id"])
            if not current["active"]:
                raise BusinessError("document_inactive", "Запись удалена.")
            if "questions_proposed" in current["extracted"]:
                return {
                    "questions_proposed": current["extracted"]["questions_proposed"],
                    "document_id": document["id"],
                }
            known = {
                " ".join(item["text"].lower().split())
                for item in self.recruitment.questions(document["vacancy_id"])
            }
            created = 0
            for item in proposed["questions"]:
                normalized = " ".join(item["text"].lower().split())
                if normalized not in known:
                    self.recruitment.save_related(
                        "question",
                        {
                            "vacancy_id": document["vacancy_id"],
                            "text": item["text"],
                            "confirmed": False,
                            "active": False,
                            "source_document_id": document["id"],
                        },
                    )
                    known.add(normalized)
                    created += 1
            self.processing.update_extraction(
                document["id"],
                {
                    "transcript": text,
                    "questions": proposed["questions"],
                    "questions_proposed": created,
                },
            )
        return {"questions_proposed": created, "document_id": document["id"]}

    def _email(self, job: dict) -> dict:
        """После начала попытки любой неизвестный исход требует ручного разбора, без автоповтора."""
        config, secrets = self.integrations.runtime("smtp")
        if not all(
            config.get(key)
            for key in ("enabled", "notifications_enabled", "email_notifications_enabled")
        ):
            raise BusinessError("smtp_disabled", "Отправка почты отключена.", 409)
        with self.uow.transaction():
            delivery = self.jobs.delivery(job["payload"]["delivery_id"], lock=True)
            if delivery["status"] == "sent":
                return {"delivery_id": delivery["id"], "status": "sent"}
            uncertain = delivery["status"] in ("sending", "uncertain")
            if uncertain:
                self.jobs.update_delivery(
                    delivery["id"],
                    {"status": "uncertain", "error_code": "delivery_outcome_unknown"},
                )
            attachments = []
            for document_id in [] if uncertain else delivery["document_ids"]:
                document = self.jobs.document(document_id)
                if not document["active"]:
                    raise BusinessError("document_inactive", "Вложение удалено.")
                with self.storage.open(document["path"]) as stream:
                    attachments.append((document["original_name"], stream.read()))
            if not uncertain:
                self.jobs.update_delivery(
                    delivery["id"], {"status": "sending", "attempts": delivery["attempts"] + 1}
                )
        if uncertain:
            raise BusinessError(
                "delivery_outcome_unknown", "Проверьте почтовый сервер перед ручным повтором.", 409
            )
        try:
            self.smtp.send(config, secrets, delivery, attachments)
        except Exception:
            self.jobs.update_delivery(
                delivery["id"], {"status": "uncertain", "error_code": "delivery_outcome_unknown"}
            )
            raise BusinessError(
                "delivery_outcome_unknown",
                "Исход SMTP не подтверждён; автоматический повтор отключён.",
                502,
            ) from None
        with self.uow.transaction():
            self.jobs.update_delivery(
                delivery["id"], {"status": "sent", "sent_at": self.clock(), "error_code": ""}
            )
            if delivery["candidate_id"] and delivery["key"].startswith("offer:"):
                self.workflow.save_offer(delivery["candidate_id"], {"status": "sent"})
            if delivery["candidate_id"] and delivery["key"].startswith("assignment:"):
                assignments = self.recruitment.related("assignment", delivery["candidate_id"])
                if assignments:
                    self.recruitment.save_related(
                        "assignment", {"status": "sent"}, assignments[0]["id"]
                    )
        return {
            "delivery_id": delivery["id"],
            "status": "sent",
            "test_mode": config.get("test_mode", True),
        }

    def _calendar(self, job: dict) -> dict:
        """ICS существует независимо; каждый внешний календарь имеет отдельный сохранённый ID."""
        interview = self.processing.interview(job["payload"]["interview_id"])
        ids = dict(interview["external_ids"])
        for slug in ("google_calendar", "yandex_calendar"):
            config, secrets = self.integrations.runtime(slug)
            if not config.get("enabled"):
                continue
            if slug == "google_calendar":
                config, secrets = self.token(slug)
                ids[slug] = self.calendars.google(config, secrets["access_token"], interview)
            else:
                ids[slug] = self.calendars.yandex(config, secrets, interview)
            self.processing.calendar_ids(interview["id"], ids)
        return {"external_ids": ids, "ics_available": True}

    def _check(self, job: dict) -> dict:
        """Отмечает connected только после реальной операции соответствующего адаптера."""
        slug = job["payload"]["slug"]
        config, secrets = self.integrations.runtime(slug)
        try:
            if not config.get("enabled"):
                raise BusinessError("disabled", "Интеграция выключена.")
            missing = [
                key
                for key in REQUIRED_FIELDS[slug]
                if not (secrets.get(key) if key in SECRET_FIELDS else config.get(key))
            ]
            if missing:
                raise BusinessError("not_configured", "Отсутствуют обязательные реквизиты.")
            result = {}
            if slug == "smtp":
                self.smtp.check(config, secrets)
                if job["payload"].get("test_email"):
                    if not config.get("test_mode"):
                        raise BusinessError(
                            "test_mode_required", "Включите тестовый режим для проверочного письма."
                        )
                    delivery = self.jobs.create_delivery(
                        {
                            "key": "smtp-test:" + job["id"],
                            "recipient": config.get("test_recipient", ""),
                            "subject": "Проверка подключения",
                            "body": "Синтетическое тестовое сообщение HR ATS. Персональных данных нет.",
                        }
                    )
                    result["delivery_id"] = delivery["id"]
            elif slug == "hh":
                config, secrets = self.token(slug)
                me = self.hh.me(config, secrets["access_token"])
                result["employer_id"] = (me.get("employer") or {}).get("id", "")
                if result["employer_id"]:
                    config["employer_id"] = result["employer_id"]
                    self.integrations.repository.save(slug, config, self.cipher.encrypt(secrets))
            elif slug == "google_calendar":
                _, secrets = self.token(slug)
                result["calendars"] = self.calendars.google_calendars(secrets["access_token"])
            elif slug == "yandex_calendar":
                result["calendars"] = [
                    {"id": str(item.id), "name": str(item.name or item.id)}
                    for item in self.calendars.yandex_calendars(config, secrets)
                ]
            elif slug == "vlm":
                result["validated"] = (
                    self.documents.extract(
                        "Кандидат: Синтетический Тестов Тестович. Образование: высшее.", "resume"
                    )
                    is not None
                )
            elif slug == "embedding":
                result["dimension"] = len(self.documents.embed("Тестовая инженерная должность"))
            elif slug == "docling":
                synthetic = self.renderer.render(
                    "Synthetic test", [("Document", "Synthetic HR ATS integration test")], "pdf"
                )
                response = self.documents.http.request(
                    "POST",
                    self.config.docling_base_url.rstrip("/") + "/v1/convert/file",
                    internal=True,
                    files={"files": ("synthetic.pdf", synthetic, "application/pdf")},
                    data={"to_formats": "md", "do_ocr": "false"},
                    headers={"X-Api-Key": secrets["api_key"]},
                    timeout=self.config.ai_timeout_seconds,
                ).json()
                if response.get("status") not in ("success", "partial_success") or not (
                    response.get("document") or {}
                ).get("md_content"):
                    raise BusinessError(
                        "docling_contract",
                        "Docling не подтвердил конвертацию синтетического PDF.",
                        502,
                    )
                result["conversion"] = response["status"]
            elif slug == "asr":
                result = self.asr.check()
            else:
                raise BusinessError(
                    "personnel_contract_missing" if slug == "onec" else "kontur_contract_missing",
                    "Не предоставлен подтверждённый API-контракт.",
                    409,
                )
            self.integrations.repository.checked(slug, "connected")
            return result
        except BusinessError as error:
            self.integrations.repository.checked(
                slug,
                error.code
                if error.code in ("disabled", "not_configured", "authorization_required")
                else "connection_error",
                error.code,
            )
            raise
        except Exception:
            self.integrations.repository.checked(slug, "connection_error", "connection_failed")
            raise

    def _offer_export(self, job: dict) -> dict:
        """Сохраняет сгенерированный документ как приватный материал кандидата."""
        candidate_id, format_name = job["payload"]["candidate_id"], job["payload"]["format"]
        candidate = self.processing.candidate(candidate_id)
        if candidate["deleted_at"]:
            raise BusinessError("candidate_erased", "Кандидат удалён.")
        offer = self.workflow.offer(candidate_id)
        if not offer or not offer["data"]:
            raise BusinessError("offer_missing", "Сначала заполните оффер.")
        template = (
            self.directory.get("offer_templates", offer["data"]["template_id"])["data"].get(
                "body", ""
            )
            if offer["data"].get("template_id")
            else ""
        )
        content = self.renderer.offer(offer["data"], format_name, template)
        saved = self.storage.save(
            BytesIO(content), "offer." + format_name, {".docx", ".xlsx", ".pdf"}
        )
        document = self.recruitment.save_related(
            "document",
            {
                **saved,
                "vacancy_id": candidate["vacancy_id"],
                "candidate_id": candidate_id,
                "kind": "offer",
                "uploaded_by_id": job["actor_id"],
                "extracted": {"offer_fingerprint": offer_fingerprint(offer["data"])},
            },
        )
        return {"document_id": document["id"], "download_url": "/documents/" + document["id"] + "/"}

    def _approval_notice(self, job: dict) -> dict:
        """Готовит уведомление только реально ожидающему назначенному участнику."""
        approval = self.workflow.approval(job["payload"]["approval_id"])
        for step in approval["steps"]:
            if step["status"] == "ready":
                recipient = self.processing.actor_email(step["assignee_id"])
                if recipient:
                    self.jobs.create_delivery(
                        {
                            "key": "approval-step:" + step["id"],
                            "recipient": recipient,
                            "subject": "Ожидает согласование HR ATS",
                            "body": "В системе HR ATS ожидает назначенное вам согласование. Откройте раздел «Мои согласования».",
                        }
                    )
        return {}

    def _shift_notice(self, job: dict) -> dict:
        """Уведомляет ГД об утверждённом людьми бюджете, без новых автоматических решений."""
        approval = self.workflow.approval(job["payload"]["approval_id"])
        if approval["status"] != "approved":
            raise BusinessError("budget_not_approved", "Бюджет ещё не согласован.")
        count = 0
        for user in self.directory.users():
            if "director" in user["permissions"] and user["email"]:
                self.jobs.create_delivery(
                    {
                        "key": "shift:" + approval["id"] + ":" + user["id"],
                        "recipient": user["email"],
                        "subject": "Утверждён бюджет вахты",
                        "body": "Согласованный бюджет: "
                        + approval["payload_snapshot"]["calculation"]["total"]
                        + " руб. Подробности доступны в HR ATS.",
                    }
                )
                count += 1
        return {"notifications_prepared": count}

    def _hh_poll(self, job: dict) -> dict:
        """Импортирует отклики по уникальному HH ID, сохраняя полный исходный API-документ."""
        config, secrets = self.token("hh")
        vacancy_id = job["payload"]["vacancy_id"]
        vacancy = self.recruitment.vacancy(Actor("", admin=True), vacancy_id)
        created = skipped = 0
        for response in self.hh.responses(
            config, secrets["access_token"], vacancy["hh_vacancy_id"]
        ):
            external_id = "hh:" + str(response["id"])
            if self.processing.hh_candidate(external_id):
                skipped += 1
                continue
            resume = self.hh.resume(config, secrets["access_token"], str(response["resume"]["id"]))
            name = " ".join(
                str(resume.get(key) or "") for key in ("last_name", "first_name", "middle_name")
            ).strip() or "Отклик HH " + str(response["id"])
            contacts = resume.get("contact") or []
            email = next(
                (
                    item.get("value", "")
                    for item in contacts
                    if (item.get("type") or {}).get("id") == "email"
                ),
                "",
            )
            phone = next(
                (
                    (item.get("value") or {}).get("formatted", "")
                    for item in contacts
                    if (item.get("type") or {}).get("id") in ("cell", "home", "work")
                    and isinstance(item.get("value"), dict)
                ),
                "",
            )
            saved = self.storage.save(
                BytesIO(json.dumps(resume, ensure_ascii=False).encode()),
                "hh-resume.json",
                {".json"},
            )
            try:
                with self.uow.transaction():
                    self.recruitment.vacancy(Actor("", admin=True), vacancy_id, lock=True)
                    if self.processing.hh_candidate(external_id):
                        self.storage.delete(saved["path"])
                        skipped += 1
                        continue
                    candidate = self.recruitment.save_candidate(
                        {
                            "vacancy_id": vacancy_id,
                            "external_response_id": external_id,
                            "source": "hh.ru",
                            "full_name": name,
                            "email": email,
                            "phone": phone,
                            "questionnaire": {"full_name": name, "email": email, "phone": phone},
                        }
                    )
                    document = self.recruitment.save_related(
                        "document",
                        {
                            **saved,
                            "candidate_id": candidate["id"],
                            "vacancy_id": vacancy_id,
                            "kind": "hh_resume",
                            "uploaded_by_id": vacancy["hr_id"] or vacancy["customer_id"],
                        },
                    )
                    self.jobs.enqueue(
                        "extract",
                        {"document_id": document["id"]},
                        "document:" + document["id"],
                        vacancy["hr_id"] or vacancy["customer_id"],
                    )
                    self.audit.record(
                        None,
                        "hh_response_imported",
                        candidate["id"],
                        vacancy_id,
                        "Импортирован новый отклик официального API HH.",
                    )
                    created += 1
            except Exception:
                self.storage.delete(saved["path"])
                raise
        return {"created": created, "skipped": skipped}

    def _hh_message(self, job: dict) -> dict:
        """Отправляет явно подготовленное человеком сообщение с ключом идемпотентности HH."""
        config, secrets = self.token("hh")
        payload = job["payload"]
        candidate = self.processing.candidate(payload["candidate_id"])
        response_id = candidate.get("external_response_id", "").removeprefix("hh:")
        detail = self.hh.request(
            "GET", "/negotiations/" + response_id, config, secrets["access_token"]
        )
        chat_id = str(detail.get("chat_id", ""))
        if not chat_id.isdigit():
            raise BusinessError(
                "hh_chat_unavailable", "HH не предоставил доступный чат отклика.", 409
            )
        result = self.hh.request(
            "POST",
            f"/common/chats/{chat_id}/messages",
            config,
            secrets["access_token"],
            json={"idempotency_key": job["id"], "text": payload["text"]},
        )
        return {"message_id": result.get("id", "")}

    def _hh_action(self, job: dict) -> dict:
        """Передаёт только уже принятое человеком состояние, не оценивая пригодность кандидата."""
        config, secrets = self.token("hh")
        payload = job["payload"]
        candidate = self.processing.candidate(payload["candidate_id"])
        if "discard" in payload["action_id"] and candidate["status"] != "rejected":
            raise BusinessError(
                "human_rejection_required",
                "Сначала уполномоченный человек должен зафиксировать отказ.",
                409,
            )
        return self.hh.action(
            config,
            secrets["access_token"],
            candidate["external_response_id"].removeprefix("hh:"),
            payload["action_id"],
            payload.get("arguments", {}),
        )

    def _hh_chat(self, job: dict) -> dict:
        """Читает одну ограниченную страницу официального чата и фактически разрешённые действия."""
        config, secrets = self.token("hh")
        candidate = self.processing.candidate(job["payload"]["candidate_id"])
        if candidate["deleted_at"]:
            raise BusinessError("candidate_erased", "Кандидат удалён.")
        response_id = str(candidate["external_response_id"]).removeprefix("hh:")
        if not response_id.isdigit():
            raise BusinessError("hh_response_id", "Кандидат не связан с откликом HH.")
        detail = self.hh.request(
            "GET", "/negotiations/" + response_id, config, secrets["access_token"]
        )
        chat_id = str(detail.get("chat_id", ""))
        if not chat_id.isdigit():
            raise BusinessError("hh_chat_unavailable", "HH не предоставил доступный чат.", 409)
        params = {"limit": 50, "order": "prev"}
        if job["payload"].get("start_message_id"):
            params["start_message_id"] = job["payload"]["start_message_id"]
        data = self.hh.request(
            "GET",
            f"/common/chats/{chat_id}/messages",
            config,
            secrets["access_token"],
            params=params,
        )
        messages = [
            {
                "id": str(row["id"]),
                "created_at": row["creation_time"],
                "author": (row.get("sender_display_info") or {}).get("name", "Участник чата"),
                "text": (row.get("payload") or {}).get("text")
                or "[Вложение или системное событие — откройте HH]",
            }
            for row in data.get("messages", [])[:50]
        ]
        messages.sort(key=lambda row: row["created_at"])
        actions = [
            {
                "id": row["id"],
                "name": row.get("name", row["id"]),
                "arguments": [
                    {
                        "id": arg["id"],
                        "name": arg.get("name", arg["id"]),
                        "required": arg.get("required", False),
                    }
                    for arg in row.get("arguments", [])
                ],
            }
            for row in detail.get("actions", [])
            if row.get("enabled", True)
        ]
        return {
            "messages": messages,
            "has_more": bool(data.get("has_more")),
            "oldest_id": messages[0]["id"] if messages else "",
            "actions": actions,
        }

    def _embedding(self, job: dict) -> dict:
        """Сохраняет только embedding названия должности."""
        position = self.directory.get("positions", job["payload"]["position_id"])
        vector = self.documents.embed(position["name"])
        self.processing.position_embedding(position["id"], vector)
        return {"dimension": len(vector)}

    def _delete_file(self, job: dict) -> dict:
        """Удаляет только внутренний путь, сохранённый уполномоченной операцией обезличивания."""
        self.storage.delete(job["payload"]["path"])
        return {}

    @timed("scheduled_jobs")
    def schedule(self) -> dict:
        """Планирует ограниченные опросы, напоминания и пятничный ФРД с устойчивыми ключами."""
        now, created = self.clock(), 0
        for pk in self.recruitment.expired_drafts(now - timedelta(days=7)):
            with self.uow.transaction():
                draft = self.recruitment.private_document(pk, lock=True)
                if draft["active"] and not draft["candidate_id"]:
                    self.recruitment.save_related(
                        "document",
                        {"active": False, "extracted": {}, "original_name": "Истёкший черновик"},
                        str(pk),
                    )
                    self.jobs.enqueue("delete_file", {"path": draft["path"]}, "discard:" + str(pk))
        for hire in self.processing.active_hires():
            local_now = now.astimezone(ZoneInfo(self.config.default_timezone))
            if local_now.weekday() == 4 and local_now.hour >= 10 and hire["manager_id"]:
                recipient = self.processing.actor_email(hire["manager_id"])
                if recipient:
                    self.jobs.create_delivery(
                        {
                            "key": f"frd:{hire['id']}:{now.date()}",
                            "recipient": recipient,
                            "subject": "ФРД сотрудника на испытательном сроке",
                            "body": "Проверьте выполнение задач и заполните ФРД сотрудника в HR ATS. Раздел «Новые сотрудники».",
                        }
                    )
                    created += 1
        onec = self.integrations.repository.get("onec")
        interval = onec["config"].get("directory_interval_hours", 0)
        if (
            onec["config"].get("enabled")
            and interval
            and onec.get("directory_state", {}).get("last_success")
        ):
            cycle = int(now.timestamp()) // (3600 * interval)
            self.jobs.enqueue("onec_directory", {"slug": "onec"}, f"onec-directory:{cycle}")
        config, _ = self.integrations.runtime("hh")
        if config.get("enabled"):
            cycle = int(now.timestamp()) // self.config.hh_poll_interval_seconds
            for vacancy in self.processing.poll_vacancies():
                self.jobs.enqueue(
                    "hh_poll", {"vacancy_id": vacancy["id"]}, f"hh-poll:{vacancy['id']}:{cycle}"
                )
        embedding, _ = self.integrations.runtime("embedding")
        if embedding.get("enabled"):
            for position in self.processing.positions_for_embedding():
                self.jobs.enqueue(
                    "embedding", {"position_id": position["id"]}, "embedding:" + position["id"]
                )
        for kind, records in self.processing.reminders().items():
            for row in records:
                recipient = (
                    self.processing.actor_email(row.get("assignee_id") or row.get("interviewer_id"))
                    if row.get("assignee_id") or row.get("interviewer_id")
                    else ""
                )
                if not recipient and row.get("candidate_id"):
                    candidate = self.processing.candidate(row["candidate_id"])
                    vacancy = self.recruitment.vacancy(
                        Actor("", admin=True), candidate["vacancy_id"]
                    )
                    recipient = self.processing.actor_email(
                        vacancy["hr_id"] or vacancy["customer_id"]
                    )
                if recipient:
                    self.jobs.create_delivery(
                        {
                            "key": f"reminder:{kind}:{row['id']}:{now.date()}",
                            "recipient": recipient,
                            "subject": "Напоминание HR ATS",
                            "body": "В системе HR ATS ожидает событие: "
                            + kind
                            + ". Проверьте назначенные задачи.",
                        }
                    )
                    created += 1
        return {"reminders_prepared": created}
