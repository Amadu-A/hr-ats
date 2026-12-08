# src/application/notifications.py
"""Подготовка почтовых поручений, экспортов и подтверждений HR без отправки из HTTP-запроса."""

from __future__ import annotations

import hashlib
import json
from io import BytesIO
from uuid import uuid4

from core.timing import timed
from domain.common import Actor, BusinessError


def offer_fingerprint(data: dict) -> str:
    """Связывает сгенерированный файл с неизменяемой версией условий оффера."""
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class NotificationService:
    """Создаёт durable поручения только после проверки состояния и прав пользователя."""

    def __init__(
        self,
        jobs,
        recruitment,
        workflow,
        processing,
        uow,
        audit,
        config,
        calendar_renderer,
        storage,
        directory,
    ):
        """Получает repositories и независимый ICS renderer в composition root."""
        self.jobs, self.recruitment, self.workflow, self.processing = (
            jobs,
            recruitment,
            workflow,
            processing,
        )
        self.uow, self.audit, self.config = uow, audit, config
        self.calendar_renderer, self.storage = calendar_renderer, storage
        self.directory = directory

    @timed("notification_prepare")
    def send(self, actor: Actor, candidate_id: str, kind: str, values: dict) -> dict:
        """Готовит тестовое, оффер, приглашение или приветствие; «отправлено» ставит только worker."""
        actor.require("recruit")
        with self.uow.transaction():
            candidate = self.recruitment.candidate(actor, candidate_id, lock=True)
            if not candidate["email"]:
                raise BusinessError("candidate_email", "Укажите email кандидата.")
            documents, key = [], ""
            if kind == "assignment":
                rows = self.recruitment.related("assignment", candidate_id)
                if not rows:
                    raise BusinessError(
                        "assignment_missing", "Тестовое ещё не готово к отправке.", 409
                    )
                assignment = rows[0]
                documents = assignment["snapshot"].get("document_ids", [])
                key = "assignment:" + assignment["id"]
                subject, body = (
                    "Тестовое задание · Нео-Терм",
                    "Просим выполнить тестовое задание. Срок: "
                    + str(assignment["deadline"] or "уточните у HR"),
                )
            elif kind == "offer":
                actor.require("view_salary")
                offer = self.workflow.offer(candidate_id)
                if not offer or offer["status"] not in ("approved", "sent"):
                    raise BusinessError(
                        "offer_not_approved", "Оффер ещё не утверждён генеральным директором.", 409
                    )
                document = self.jobs.document(values["document_id"])
                if (
                    document["candidate_id"] != candidate_id
                    or document["kind"] != "offer"
                    or document["extracted"].get("offer_fingerprint")
                    != offer_fingerprint(offer["data"])
                ):
                    raise BusinessError(
                        "offer_file_version",
                        "Сформируйте файл текущей утверждённой версии оффера.",
                        409,
                    )
                documents, key = [document["id"]], "offer:" + offer["id"]
                subject, body = (
                    "Предложение о работе · Нео-Терм",
                    "Направляем согласованное предложение о работе. Просим связаться с ответственным HR.",
                )
            elif kind == "interview":
                interview = self.processing.interview(values["interview_id"])
                if interview["candidate_id"] != candidate_id:
                    raise BusinessError(
                        "interview_candidate", "Встреча относится к другому кандидату."
                    )
                ics = self.calendar_renderer(interview, self.config.default_timezone)
                saved = self.storage.save(BytesIO(ics), "interview.ics", {".ics"})
                document = self.recruitment.save_related(
                    "document",
                    {
                        **saved,
                        "vacancy_id": candidate["vacancy_id"],
                        "candidate_id": candidate_id,
                        "kind": "calendar",
                        "uploaded_by_id": actor.id,
                    },
                )
                documents, key = (
                    [document["id"]],
                    "interview:"
                    + interview["id"]
                    + ":"
                    + interview["starts_at"]
                    + ":"
                    + interview["status"],
                )
                subject, body = (
                    "Собеседование · Нео-Терм",
                    "Приглашение на встречу во вложении. Начало: " + interview["starts_at"],
                )
            elif kind == "welcome":
                hire = self.workflow.hire(candidate_id)
                if not hire:
                    raise BusinessError("hire_missing", "Карточка выхода не создана.")
                key, subject, body = (
                    "welcome:" + hire["id"],
                    "Добро пожаловать в Нео-Терм",
                    "Ждём вас " + hire["start_date"] + ". По вопросам выхода свяжитесь с вашим HR.",
                )
            else:
                raise BusinessError("notification_kind", "Неизвестный вид письма.")
            template = next(
                (
                    row["data"]
                    for row in self.directory.list("email_templates")
                    if row["active"] and row["name"] == kind
                ),
                {},
            )
            replacements = {"full_name": candidate["full_name"], "body": body}
            subject, body = template.get("subject") or subject, template.get("body") or body
            for name, value in replacements.items():
                subject = subject.replace("{{" + name + "}}", str(value))
                body = body.replace("{{" + name + "}}", str(value))
            result = self.jobs.create_delivery(
                {
                    "key": key,
                    "candidate_id": candidate_id,
                    "recipient": candidate["email"],
                    "subject": subject,
                    "body": values.get("body") or body,
                    "document_ids": documents,
                },
                actor_id=actor.id,
                retry_unattempted=True,
            )
            self.audit.record(
                actor.id,
                "email_queued",
                result["id"],
                candidate["vacancy_id"],
                "Подготовлена отправка: " + kind,
            )
        return {
            key: value
            for key, value in result.items()
            if key not in ("body", "recipient", "document_ids")
        }

    def export_offer(self, actor: Actor, candidate_id: str, format_name: str) -> dict:
        """Ставит генерацию документа в очередь и возвращает реальный статус задания."""
        actor.require("recruit")
        actor.require("view_salary")
        self.recruitment.candidate(actor, candidate_id)
        if format_name not in ("docx", "xlsx", "pdf"):
            raise BusinessError("export_format", "Выберите DOCX, XLSX или PDF.")
        offer = self.workflow.offer(candidate_id)
        if not offer or not offer["data"]:
            raise BusinessError("offer_missing", "Сначала заполните оффер.")
        return self.jobs.enqueue(
            "offer_export",
            {"candidate_id": candidate_id, "format": format_name},
            f"offer-export:{offer['id']}:{offer_fingerprint(offer['data'])}:{format_name}",
            actor.id,
        )

    def confirm_screening(
        self, actor: Actor, candidate_id: str, document_id: str, comment: str
    ) -> dict:
        """HR подтверждает реальный оригинал; AI не может подтвердить отчёт самостоятельно."""
        actor.require("recruit")
        actor.require("view_screening")
        if not comment.strip():
            raise BusinessError("screening_comment", "Укажите результат ручной проверки отчёта.")
        with self.uow.transaction():
            candidate = self.recruitment.candidate(actor, candidate_id, lock=True)
            document = self.jobs.document(document_id)
            if (
                document["candidate_id"] != candidate_id
                or document["kind"] != "screening"
                or not document["active"]
            ):
                raise BusinessError(
                    "screening_document", "Выберите оригинал отчёта этого кандидата."
                )
            screening = {
                **candidate["screening"],
                "document_id": document_id,
                "review_comment": comment,
            }
            self.recruitment.save_candidate(
                {
                    "screening": screening,
                    "screening_confirmed": True,
                    "screening_checked_by_id": actor.id,
                },
                candidate_id,
            )
            self.audit.record(
                actor.id,
                "screening_confirmed",
                candidate_id,
                candidate["vacancy_id"],
                "HR проверил оригинал отчёта СБ.",
            )
        return {"confirmed": True}

    def evaluate_assignment(self, actor: Actor, candidate_id: str, values: dict) -> dict:
        """Сохраняет оценку тестового после ручной загрузки ответа кандидата."""
        actor.require("recruit")
        with self.uow.transaction():
            candidate = self.recruitment.candidate(actor, candidate_id, lock=True)
            assignments = self.recruitment.related("assignment", candidate_id)
            if not assignments or not values.get("comment"):
                raise BusinessError(
                    "assignment_evaluation", "Нужно тестовое задание и комментарий к оценке."
                )
            if not any(
                row["kind"] == "test_answer" and row["active"]
                for row in self.recruitment.related("document", candidate_id)
            ):
                raise BusinessError(
                    "assignment_answer", "Сначала загрузите ответ кандидата на тестовое."
                )
            evaluation = {
                "score": values.get("score"),
                "conclusion": values.get("conclusion", ""),
                "comment": values["comment"],
                "author_id": actor.id,
            }
            result = self.recruitment.save_related(
                "assignment",
                {"evaluation": evaluation, "status": "evaluated"},
                assignments[0]["id"],
            )
            self.audit.record(
                actor.id,
                "assignment_evaluated",
                result["id"],
                candidate["vacancy_id"],
                "Оценено тестовое задание.",
            )
        return result

    def hh_command(self, actor: Actor, candidate_id: str, kind: str, values: dict) -> dict:
        """Готовит явную отправку сообщения или синхронизацию уже принятого человеком решения."""
        actor.require("recruit")
        candidate = self.recruitment.candidate(actor, candidate_id)
        if not str(candidate.get("external_response_id", "")).startswith("hh:") or kind not in (
            "hh_message",
            "hh_action",
            "hh_chat",
        ):
            raise BusinessError("hh_candidate", "Кандидат не связан с откликом HH.")
        if kind == "hh_message" and not str(values.get("text", "")).strip():
            raise BusinessError("hh_message_empty", "Введите сообщение.")
        payload = {
            "candidate_id": candidate_id,
            **{
                key: values[key]
                for key in ("text", "action_id", "arguments", "start_message_id")
                if key in values
            },
        }
        return self.jobs.enqueue(kind, payload, kind + ":" + str(uuid4()), actor.id)

    def job(self, actor: Actor, pk: str) -> dict:
        """Автор видит состояние своего задания; чужие поручения скрыты."""
        result = self.jobs.get(pk)
        if str(result["actor_id"]) != actor.id and not actor.admin:
            raise BusinessError("forbidden", "Чужое задание недоступно.", 403)
        return result

    def job_action(self, actor: Actor, pk: str, action: str) -> dict:
        """Проверяет авторство перед отменой или повтором безопасного задания."""
        self.job(actor, pk)
        return self.jobs.action(actor, pk, action)

    def ics(self, actor: Actor, interview_id: str) -> bytes:
        """Проверяет доступ к конкретному кандидату перед скачиванием приглашения."""
        interview = self.processing.interview(interview_id)
        self.recruitment.candidate(actor, interview["candidate_id"])
        return self.calendar_renderer(interview, self.config.default_timezone)
