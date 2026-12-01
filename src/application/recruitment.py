# src/application/recruitment.py
"""Единые операции вакансий, анкет, вопросов, интервью и загрузки оригиналов."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from application.recruitment_ports import RecruitmentRepository
from core.timing import timed
from domain.common import Actor, BusinessError
from domain.recruitment import QUESTIONNAIRE_FIELDS, approval_blockers, completeness, validate_route


def redact_vacancy(actor: Actor, vacancy: dict) -> dict:
    """Убирает финансовые поля и внутренние настройки для непривилегированного читателя."""
    result = dict(vacancy)
    if not actor.allows("view_salary"):
        result["profile"] = {
            key: value
            for key, value in vacancy["profile"].items()
            if key not in ("salary", "salary_matrix", "ktu", "overtime", "shift_rates")
        }
    return result


def redact_candidate(actor: Actor, candidate: dict) -> dict:
    """Исключает зарплату и материалы СБ до сериализации в HTML или JSON."""
    result = dict(candidate)
    if not actor.allows("view_screening"):
        for key in ("screening", "stop_factors", "stop_explanation", "screening_checked_by_id"):
            result.pop(key, None)
    if not actor.allows("view_salary"):
        result.pop("shift_budget", None)
        result["questionnaire"] = {
            key: value for key, value in result["questionnaire"].items() if key != "desired_income"
        }
        result["ai_suggestions"] = {
            key: value for key, value in result["ai_suggestions"].items() if key != "desired_income"
        }
    return result


class RecruitmentService:
    """Координирует подбор, сохраняя SQL, файлы и брокер за внедрёнными портами."""

    def __init__(
        self,
        repository: RecruitmentRepository,
        directory,
        jobs,
        uow,
        audit,
        storage,
        profile_reader,
    ):
        """Получает зависимости извне; не создаёт ORM и HTTP клиентов."""
        self.repository, self.directory, self.jobs = repository, directory, jobs
        self.uow, self.audit, self.storage = uow, audit, storage
        self.profile_reader = profile_reader

    def board(self, actor: Actor, filters: dict) -> list[dict]:
        """Формирует доску только из доступных вакансий."""
        return [redact_vacancy(actor, item) for item in self.repository.vacancies(actor, filters)]

    def vacancy(self, actor: Actor, pk: str) -> dict:
        """Открывает вакансию с доступными кандидатами, вопросами и историей."""
        vacancy = self.repository.vacancy(actor, pk)
        result = redact_vacancy(actor, vacancy)
        result["candidates"] = [
            redact_candidate(actor, candidate)
            for candidate in self.repository.candidates(actor, pk)
        ]
        result["questions"] = self.repository.questions(pk)
        if not (actor.allows("recruit") or actor.allows("edit_profile")):
            result["questions"] = [
                question for question in result["questions"] if question["confirmed"]
            ]
        result["history"] = self.repository.history(pk)
        result["documents"] = (
            [
                {key: value for key, value in item.items() if key not in ("path", "extracted")}
                for item in self.repository.vacancy_documents(pk)
            ]
            if actor.allows("recruit")
            else []
        )
        return result

    @timed("vacancy_create")
    def create_vacancy(self, actor: Actor, values: dict) -> dict:
        """Снимает профиль/маршрут должности и создаёт заявку «Ждёт HR»."""
        actor.require("request_vacancy")
        unit = self.directory.repository.get("units", values["unit_id"])
        position = (
            self.directory.repository.get("positions", values["position_id"])
            if values.get("position_id")
            else None
        )
        if position and position["unit_id"] != unit["id"]:
            raise BusinessError(
                "position_unit", "Должность не относится к выбранному подразделению."
            )
        title = str(position["name"] if position else values.get("title", "")).strip()
        if not title:
            raise BusinessError("title_required", "Укажите должность.")
        count = int(values.get("headcount", 1))
        if not 1 <= count <= 1000:
            raise BusinessError("headcount", "Количество сотрудников должно быть от 1 до 1000.")
        customer_employee_id = values.get("customer_employee_id") or None
        if customer_employee_id:
            self.directory.repository.get("employees", customer_employee_id)
        profile_upload, imported_profile, saved_profile = values.get("_profile_file"), None, None
        if profile_upload:
            if not hasattr(profile_upload, "read") or not str(profile_upload.name).lower().endswith(
                ".xlsx"
            ):
                raise BusinessError(
                    "profile_file", "Профиль загружается в формате XLSX по шаблону справочника."
                )
            content = profile_upload.read(10 * 1024 * 1024 + 1)
            if len(content) > 10 * 1024 * 1024:
                raise BusinessError("profile_size", "Файл профиля должен быть меньше 10 МБ.")
            rows = self.profile_reader.read(content, profile_upload.name)["rows"]
            profiles = [
                row["values"]["profile"]
                for row in rows
                if row["kind"] == "positions"
                and isinstance(row.get("values", {}).get("profile"), dict)
            ]
            if len(profiles) != 1:
                raise BusinessError(
                    "profile_rows", "В файле нужна одна строка positions с объектом profile."
                )
            imported_profile = profiles[0]
            if not actor.allows("view_salary"):
                imported_profile = {
                    key: value
                    for key, value in imported_profile.items()
                    if key not in ("salary", "salary_matrix", "ktu", "overtime", "shift_rates")
                }
            from io import BytesIO

            saved_profile = self.storage.save(BytesIO(content), profile_upload.name, {".xlsx"})
        try:
            return self._create_vacancy(
                actor,
                values,
                unit,
                position,
                title,
                count,
                customer_employee_id,
                imported_profile,
                saved_profile,
            )
        except Exception:
            if saved_profile:
                self.storage.delete(saved_profile["path"])
            raise

    def _create_vacancy(
        self,
        actor,
        values,
        unit,
        position,
        title,
        count,
        customer_employee_id,
        imported_profile,
        saved_profile,
    ) -> dict:
        """Сохраняет заявку и оригинал проверенного Excel-профиля в одной транзакции."""
        with self.uow.transaction():
            data = {
                "title": title[:250],
                "unit_id": unit["id"],
                "position_id": position["id"] if position else None,
                "customer_id": actor.id,
                "customer_employee_id": customer_employee_id,
                "headcount": count,
                "comment": values.get("comment", ""),
                "employment_type": values.get("employment_type", "office"),
                "profile": imported_profile
                if imported_profile is not None
                else position["profile"]
                if position
                else {},
                "route": position["route"] if position else [],
            }
            result = self.repository.save_vacancy(data)
            if saved_profile:
                self.repository.save_related(
                    "document",
                    {
                        **saved_profile,
                        "vacancy_id": result["id"],
                        "kind": "profile",
                        "uploaded_by_id": actor.id,
                    },
                )
            for index, question in enumerate(result["profile"].get("questions", [])):
                self.repository.save_related(
                    "question",
                    {
                        "vacancy_id": result["id"],
                        "text": question["text"],
                        "expected_answer": question.get("expected_answer", ""),
                        "group": question.get("group", "hard_general"),
                        "order": index,
                    },
                )
            self.audit.record(
                actor.id, "vacancy_created", result["id"], result["id"], "Создана заявка. Ждёт HR."
            )
        return redact_vacancy(actor, result)

    @timed("vacancy_claim")
    def claim(self, actor: Actor, pk: str) -> dict:
        """Назначает HR с блокировкой; повтор своего запроса безопасен."""
        actor.require("recruit")
        with self.uow.transaction():
            vacancy = self.repository.vacancy(actor, pk, lock=True)
            if vacancy["hr_id"] == actor.id:
                return redact_vacancy(actor, vacancy)
            if vacancy["hr_id"] or vacancy["status"] != "new":
                raise BusinessError("already_claimed", "Вакансия уже взята в работу.", 409)
            result = self.repository.save_vacancy({"hr_id": actor.id, "status": "recruiting"}, pk)
            self.audit.record(actor.id, "vacancy_claimed", pk, pk, "Заявка взята в подбор.")
        return redact_vacancy(actor, result)

    @timed("vacancy_update")
    def update_vacancy(self, actor: Actor, pk: str, values: dict) -> dict:
        """Меняет профиль, вопросы или новый маршрут; активные согласования сохраняют снимки."""
        actor.require("edit_profile")
        with self.uow.transaction():
            vacancy = self.repository.vacancy(actor, pk, lock=True)
            data = {
                key: values[key]
                for key in ("profile", "test_task", "it_template", "hh_vacancy_id")
                if key in values
            }
            if "profile" in data:
                data["profile"] = {**vacancy["profile"], **data["profile"]}
            if "profile" in data and not actor.allows("view_salary"):
                for key in ("salary", "salary_matrix", "ktu", "overtime", "shift_rates"):
                    data["profile"].pop(key, None)
                    if key in vacancy["profile"]:
                        data["profile"][key] = vacancy["profile"][key]
            if "route" in values:
                validate_route(values["route"])
                self.directory.validate_assignees(values["route"])
                data.update(route=values["route"], route_version=vacancy["route_version"] + 1)
            if "test_task" in data:
                if not 1 <= int(data["test_task"].get("days", 7)) <= 365:
                    raise BusinessError(
                        "test_deadline", "Срок задания должен быть от 1 до 365 дней."
                    )
                if len(data["test_task"].get("document_ids", [])) > 3:
                    raise BusinessError(
                        "test_files", "К тестовому заданию можно приложить до трёх файлов."
                    )
                for document_id in data["test_task"].get("document_ids", []):
                    document = self.jobs.document(document_id)
                    if document["vacancy_id"] != pk or document["kind"] != "test_task":
                        raise BusinessError(
                            "test_file", "Файл тестового задания не принадлежит вакансии."
                        )
            result = self.repository.save_vacancy(data, pk)
            self.audit.record(actor.id, "vacancy_updated", pk, pk, "Обновлены параметры вакансии.")
        return redact_vacancy(actor, result)

    def candidate(self, actor: Actor, pk: str) -> dict:
        """Даёт карточку с блокерами и персональным авторством интервью/мнений."""
        if not any(actor.allows(key) for key in ("recruit", "interview", "decide")):
            raise BusinessError("forbidden", "Нет доступа к анкетам кандидатов.", 403)
        candidate = self.repository.candidate(actor, pk)
        vacancy = self.repository.vacancy(actor, candidate["vacancy_id"])
        interviews = self.repository.related("interview", pk)
        opinions = self.repository.related("opinion", pk)
        result = redact_candidate(actor, candidate)
        result.update(
            completeness=completeness(candidate["questionnaire"]),
            blockers=approval_blockers(candidate, interviews, opinions, vacancy["route"]),
            interviews=interviews,
            opinions=opinions,
            assignments=self.repository.related("assignment", pk),
            vacancy=redact_vacancy(actor, vacancy),
        )
        result["documents"] = [
            {key: value for key, value in item.items() if key not in ("path", "extracted")}
            for item in self.repository.related("document", pk)
            if item["active"] and self._document_allowed(actor, item["kind"])
        ]
        result["jobs"] = self.jobs.for_candidate(actor, pk)
        chats = [
            row["result"]
            for row in result["jobs"]
            if row["kind"] == "hh_chat" and row["status"] == "succeeded"
        ]
        messages = {
            message["id"]: message for chat in chats for message in chat.get("messages", [])
        }
        result["hh_chat"] = {
            **(chats[0] if chats else {}),
            "messages": sorted(messages.values(), key=lambda message: message["created_at"]),
        }
        skills = {}
        for interview in interviews:
            for skill, score in interview["scores"].items():
                skills.setdefault(skill, []).append(score)
        result["skill_scores"] = [
            {"skill": skill, "average": round(sum(scores) / len(scores), 2), "count": len(scores)}
            for skill, scores in skills.items()
        ]
        self.audit.record(
            actor.id, "candidate_read", pk, candidate["vacancy_id"], "Просмотр карточки кандидата."
        )
        return result

    @timed("candidate_create")
    def create_candidate(self, actor: Actor, vacancy_id: str, values: dict) -> dict:
        """Создаёт ручную карточку; документы добавляются отдельной защищённой операцией."""
        actor.require("recruit")
        with self.uow.transaction():
            vacancy = self.repository.vacancy(actor, vacancy_id, lock=True)
            if vacancy["status"] == "closed":
                raise BusinessError("vacancy_closed", "Вакансия закрыта.", 409)
            name = str(values.get("full_name", "")).strip()
            if not name:
                raise BusinessError("name_required", "Укажите ФИО кандидата.")
            questionnaire = {key: values[key] for key in QUESTIONNAIRE_FIELDS if key in values}
            if "desired_income" in questionnaire:
                actor.require("view_salary")
            questionnaire["full_name"] = name
            result = self.repository.save_candidate(
                {
                    "vacancy_id": vacancy_id,
                    "full_name": name[:250],
                    "email": values.get("email", ""),
                    "phone": values.get("phone", ""),
                    "questionnaire": questionnaire,
                }
            )
            self.audit.record(
                actor.id, "candidate_created", result["id"], vacancy_id, "Добавлен кандидат."
            )
        return redact_candidate(actor, result)

    @timed("candidate_update")
    def update_candidate(self, actor: Actor, pk: str, values: dict) -> dict:
        """Сохраняет ручные значения и подтверждённые поля; результат AI сам их не заменяет."""
        actor.require("recruit")
        with self.uow.transaction():
            candidate = self.repository.candidate(actor, pk, lock=True)
            questionnaire = dict(candidate["questionnaire"])
            supplied = values.get("questionnaire", {})
            if "desired_income" in supplied:
                actor.require("view_salary")
            questionnaire.update(
                {key: value for key, value in supplied.items() if key in QUESTIONNAIRE_FIELDS}
            )
            data = {
                "questionnaire": questionnaire,
                "confirmed_fields": sorted(
                    set(candidate["confirmed_fields"]) | (set(supplied) & set(QUESTIONNAIRE_FIELDS))
                ),
            }
            for key in ("full_name", "email", "phone"):
                if key in supplied:
                    data[key] = str(supplied[key])
            if "stop_factors" in values or "stop_explanation" in values:
                actor.require("view_screening")
                data.update(
                    {
                        key: values[key]
                        for key in ("stop_factors", "stop_explanation", "screening_required")
                        if key in values
                    }
                )
            result = self.repository.save_candidate(data, pk)
            self.audit.record(
                actor.id,
                "candidate_updated",
                pk,
                candidate["vacancy_id"],
                "Анкета проверена и изменена HR.",
            )
        return redact_candidate(actor, result)

    @timed("interview_schedule")
    def schedule_interview(self, actor: Actor, candidate_id: str, values: dict) -> dict:
        """Планирует встречу, фиксирует вопросы и ставит календарь/приглашение в outbox."""
        actor.require("recruit")
        with self.uow.transaction():
            candidate = self.repository.candidate(actor, candidate_id, lock=True)
            users = {user["id"]: user for user in self.directory.repository.users()}
            interviewer = users.get(str(values["interviewer_id"]))
            if not interviewer or not (
                interviewer["admin"] or "interview" in interviewer["permissions"]
            ):
                raise BusinessError(
                    "interviewer", "Выберите активного интервьюера с соответствующим правом."
                )
            start, end = (
                datetime.fromisoformat(str(values["starts_at"])),
                datetime.fromisoformat(str(values["ends_at"])),
            )
            if (
                start.tzinfo is None
                or end.tzinfo is None
                or end <= start
                or end - start > timedelta(hours=8)
            ):
                raise BusinessError(
                    "interview_time",
                    "Укажите часовой пояс и корректный интервал встречи до 8 часов.",
                )
            result = self.repository.save_related(
                "interview",
                {
                    "candidate_id": candidate_id,
                    "interviewer_id": interviewer["id"],
                    "starts_at": start,
                    "ends_at": end,
                    "kind": values.get("kind", "hr"),
                    "question_snapshot": [
                        question
                        for question in self.repository.questions(candidate["vacancy_id"])
                        if question["active"] and question["confirmed"]
                    ],
                },
            )
            self.repository.save_candidate({"status": "interview"}, candidate_id)
            self.jobs.enqueue(
                "calendar",
                {"interview_id": result["id"]},
                "calendar:" + result["id"] + ":create",
                actor.id,
            )
            self.audit.record(
                actor.id,
                "interview_scheduled",
                result["id"],
                candidate["vacancy_id"],
                "Назначено собеседование.",
            )
        return result

    @timed("interview_complete")
    def complete_interview(
        self, actor: Actor, candidate_id: str, interview_id: str, values: dict
    ) -> dict:
        """Сохраняет ответы только назначенного интервьюера; первое интервью готовит тестовое."""
        actor.require("interview")
        with self.uow.transaction():
            candidate = self.repository.candidate(actor, candidate_id, lock=True)
            interview = next(
                (
                    row
                    for row in self.repository.related("interview", candidate_id)
                    if row["id"] == interview_id
                ),
                None,
            )
            if not interview or interview["interviewer_id"] != actor.id:
                raise BusinessError(
                    "interview_assignee", "Это собеседование назначено другому пользователю.", 403
                )
            if interview["status"] == "cancelled":
                raise BusinessError("interview_cancelled", "Встреча отменена.", 409)
            scores = values.get("scores", {})
            if any(not isinstance(value, int) or not 1 <= value <= 5 for value in scores.values()):
                raise BusinessError("score", "Оценки ЗУН должны быть целыми числами от 1 до 5.")
            known = {question["id"] for question in interview["question_snapshot"]}
            if set(values.get("answers", {})) - known:
                raise BusinessError(
                    "question_snapshot", "Ответ относится к вопросу вне снимка интервью."
                )
            result = self.repository.save_related(
                "interview",
                {"answers": values.get("answers", {}), "scores": scores, "status": "completed"},
                interview_id,
            )
            vacancy = self.repository.vacancy(actor, candidate["vacancy_id"])
            if vacancy["test_task"] and not self.repository.related("assignment", candidate_id):
                self.repository.save_related(
                    "assignment",
                    {
                        "candidate_id": candidate_id,
                        "snapshot": vacancy["test_task"],
                        "deadline": datetime.now().astimezone()
                        + timedelta(days=int(vacancy["test_task"].get("days", 7))),
                    },
                )
            self.audit.record(
                actor.id,
                "interview_completed",
                interview_id,
                candidate["vacancy_id"],
                "Собеседование завершено; ответы и оценки сохранены.",
            )
        return result

    @timed("interview_change")
    def change_interview(
        self, actor: Actor, candidate_id: str, interview_id: str, values: dict
    ) -> dict:
        """Переносит или отменяет назначенную встречу, сохраняя UID и увеличивая версию ICS."""
        actor.require("recruit")
        comment = str(values.get("comment", "")).strip()
        if not comment:
            raise BusinessError("interview_comment", "Укажите причину переноса или отмены.")
        with self.uow.transaction():
            candidate = self.repository.candidate(actor, candidate_id, lock=True)
            previous = next(
                (
                    row
                    for row in self.repository.related("interview", candidate_id)
                    if row["id"] == interview_id
                ),
                None,
            )
            if not previous or previous["status"] != "scheduled":
                raise BusinessError(
                    "interview_state", "Изменять можно только назначенную встречу.", 409
                )
            data = {"sequence": previous["sequence"] + 1}
            if values.get("action") == "cancel":
                data["status"] = "cancelled"
            elif values.get("action") == "reschedule":
                start, end = (
                    datetime.fromisoformat(values["starts_at"]),
                    datetime.fromisoformat(values["ends_at"]),
                )
                if (
                    start.tzinfo is None
                    or end.tzinfo is None
                    or end <= start
                    or end - start > timedelta(hours=8)
                ):
                    raise BusinessError(
                        "interview_time", "Укажите часовой пояс и интервал встречи до 8 часов."
                    )
                data.update(starts_at=start, ends_at=end)
            else:
                raise BusinessError("interview_action", "Неизвестное действие над встречей.")
            result = self.repository.save_related("interview", data, interview_id)
            self.jobs.enqueue(
                "calendar",
                {"interview_id": interview_id},
                f"calendar:{interview_id}:{data['sequence']}",
                actor.id,
            )
            self.audit.record(
                actor.id,
                "interview_" + values["action"],
                interview_id,
                candidate["vacancy_id"],
                comment[:500],
            )
        return result

    def close_vacancy(self, actor: Actor, pk: str, comment: str) -> dict:
        """Закрывает вакансию явным решением HR; найм одного сотрудника не закрывает её автоматически."""
        actor.require("recruit")
        if not comment.strip():
            raise BusinessError("close_comment", "Укажите причину закрытия вакансии.")
        with self.uow.transaction():
            vacancy = self.repository.vacancy(actor, pk, lock=True)
            if vacancy["status"] == "closed":
                return redact_vacancy(actor, vacancy)
            if self.repository.pending_approvals(pk):
                raise BusinessError(
                    "approval_pending", "Сначала завершите активные согласования вакансии.", 409
                )
            result = self.repository.save_vacancy(
                {"status": "closed", "closed_at": datetime.now(UTC)}, pk
            )
            self.audit.record(actor.id, "vacancy_closed", pk, pk, comment[:500])
        return redact_vacancy(actor, result)

    @timed("opinion_save")
    def opinion(self, actor: Actor, candidate_id: str, values: dict) -> dict:
        """Автор оставляет собственное мнение с обязательным комментарием."""
        actor.require("interview")
        comment = str(values.get("comment", "")).strip()
        if not comment or values.get("decision") not in ("recommend", "reserve", "reject"):
            raise BusinessError(
                "opinion_comment", "Выберите решение и добавьте обязательный комментарий."
            )
        with self.uow.transaction():
            candidate = self.repository.candidate(actor, candidate_id, lock=True)
            vacancy = self.repository.vacancy(actor, candidate["vacancy_id"])
            assigned = {
                str(item["assignee_id"])
                for item in vacancy["route"]
                if item.get("kind") == "interview"
            } | {
                item["interviewer_id"]
                for item in self.repository.related("interview", candidate_id)
            }
            if actor.id not in assigned:
                raise BusinessError(
                    "opinion_assignee", "Вы не назначены интервьюером этого кандидата.", 403
                )
            previous = next(
                (
                    row
                    for row in self.repository.related("opinion", candidate_id)
                    if row["author_id"] == actor.id
                ),
                None,
            )
            result = self.repository.save_related(
                "opinion",
                {
                    "candidate_id": candidate_id,
                    "author_id": actor.id,
                    "decision": values["decision"],
                    "comment": comment,
                },
                previous["id"] if previous else None,
            )
            self.audit.record(
                actor.id,
                "opinion_saved",
                result["id"],
                candidate["vacancy_id"],
                "Сохранено мнение интервьюера.",
            )
        return result

    def save_question(self, actor: Actor, vacancy_id: str, values: dict, pk=None) -> dict:
        """Редактирует и подтверждает вопрос без удаления его истории."""
        actor.require("edit_profile")
        self.repository.vacancy(actor, vacancy_id)
        if pk and not any(row["id"] == pk for row in self.repository.questions(vacancy_id)):
            raise BusinessError("not_found", "Вопрос не найден.", 404)
        data = {
            key: value
            for key, value in values.items()
            if key in ("text", "expected_answer", "group", "order", "active", "confirmed")
        }
        if not str(data.get("text", "")).strip():
            raise BusinessError("question_text", "Укажите формулировку вопроса.")
        if data.get("group", "hard_general") not in ("hard_general", "hard_position", "values"):
            raise BusinessError("question_group", "Неизвестная группа вопроса.")
        with self.uow.transaction():
            result = self.repository.save_related(
                "question", {"vacancy_id": vacancy_id, **data}, pk
            )
            self.audit.record(
                actor.id, "question_saved", result["id"], vacancy_id, "Изменён вопрос вакансии."
            )
        return result

    def _document_allowed(self, actor: Actor, kind: str) -> bool:
        """Применяет ограничения материалов СБ и финансовых документов."""
        if kind == "screening":
            return actor.allows("view_screening")
        if kind in ("offer", "signed_offer"):
            return actor.allows("view_salary")
        return actor.allows("recruit")

    @timed("document_upload")
    def upload(
        self,
        actor: Actor,
        vacancy_id: str,
        candidate_id: str | None,
        kind: str,
        stream,
        name: str,
        basis: str = "",
    ) -> dict:
        """Сохраняет оригинал до постановки обработки; удаляет orphan при откате записи БД."""
        actor.require("recruit")
        self.repository.vacancy(actor, vacancy_id)
        if (
            candidate_id
            and self.repository.candidate(actor, candidate_id)["vacancy_id"] != vacancy_id
        ):
            raise BusinessError("document_candidate", "Кандидат относится к другой вакансии.")
        allowed_kinds = {
            "resume",
            "screening",
            "recording",
            "test_task",
            "test_answer",
            "signed_offer",
            "employment",
            "other",
        }
        if kind not in allowed_kinds:
            raise BusinessError("document_kind", "Неизвестный тип материала.")
        if kind == "screening":
            actor.require("view_screening")
        if kind == "recording" and not basis.strip():
            raise BusinessError("recording_basis", "Укажите основание обработки записи интервью.")
        allowed = (
            {".mp3", ".wav", ".m4a", ".mp4", ".webm", ".ogg"}
            if kind == "recording"
            else {".pdf", ".docx", ".xlsx"}
        )
        if kind == "resume":
            allowed = {".pdf", ".docx"}
        elif kind == "screening":
            allowed = {".pdf"}
        saved = self.storage.save(stream, name, allowed)
        try:
            with self.uow.transaction():
                result = self.repository.save_related(
                    "document",
                    {
                        **saved,
                        "vacancy_id": vacancy_id,
                        "candidate_id": candidate_id,
                        "kind": kind,
                        "uploaded_by_id": actor.id,
                        "processing_basis": basis,
                    },
                )
                if kind in ("resume", "screening", "recording"):
                    self.jobs.enqueue(
                        "asr" if kind == "recording" else "extract",
                        {"document_id": result["id"]},
                        "document:" + result["id"],
                        actor.id,
                    )
                self.audit.record(
                    actor.id,
                    "document_uploaded",
                    result["id"],
                    vacancy_id,
                    "Загружен оригинал документа: " + kind,
                )
        except Exception:
            self.storage.delete(saved["path"])
            raise
        return {key: value for key, value in result.items() if key not in ("path", "extracted")}

    def download(self, actor: Actor, document_id: str):
        """Проверяет доступ до открытия private volume; пути пользователя не принимаются."""
        document = self.jobs.document(document_id)
        self.repository.vacancy(actor, document["vacancy_id"])
        if document["candidate_id"]:
            self.repository.candidate(actor, document["candidate_id"])
        if not document["active"] or not self._document_allowed(actor, document["kind"]):
            raise BusinessError("forbidden", "Файл недоступен.", 403)
        self.audit.record(
            actor.id,
            "document_downloaded",
            document_id,
            document["vacancy_id"],
            "Скачивание документа.",
        )
        return self.storage.open(document["path"]), document["original_name"]
