# src/repositories/jobs.py
"""Durable outbox, lease выполнения и состояния SMTP; повтор брокерного сообщения безопасен."""

from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from domain.common import Actor, BusinessError
from persistence_app import models as m
from repositories.common import dto, get_record
from repositories.recruitment import RELATED

JOB_FIELDS = (
    "id key kind status attempts available_at lease_until error_code result actor_id created_at"
)


class DjangoJobRepository:
    """Одна запись PostgreSQL служит источником истины независимо от RabbitMQ."""

    def enqueue(self, kind: str, payload: dict, key: str, actor_id: str | None = None) -> dict:
        """Создаёт только отсутствующее поручение с устойчивым ключом дедупликации."""
        row, _ = m.Job.objects.get_or_create(
            key=key,
            defaults={
                "kind": kind,
                "payload": payload,
                "actor_id": actor_id,
                "available_at": timezone.now(),
            },
        )
        return dto(row, JOB_FIELDS)

    def due(self) -> list[dict]:
        """Возвращает не более 50 поручений для повторяемой безопасной публикации UUID."""
        now = timezone.now()
        query = m.Job.objects.filter(
            Q(status="queued", available_at__lte=now) | Q(status="running", lease_until__lt=now)
        ).filter(Q(published_at__isnull=True) | Q(published_at__lt=now - timedelta(seconds=60)))
        return [dto(row, "id kind") for row in query.order_by("created_at")[:50]]

    def published(self, pk: str) -> None:
        """Фиксирует успешный publish; падение между publish и отметкой даёт безопасный дубль."""
        m.Job.objects.filter(pk=pk).update(published_at=timezone.now())

    def claim(self, pk: str, lease_seconds: int, max_attempts: int) -> dict | None:
        """Захватывает просроченный lease либо queued задание под row lock."""
        with transaction.atomic():
            row = get_record(m.Job, pk, lock=True)
            now = timezone.now()
            if (
                row.status not in ("queued", "running")
                or (row.status == "running" and row.lease_until and row.lease_until > now)
                or row.available_at > now
            ):
                return None
            if row.attempts >= max_attempts:
                row.status, row.error_code = "failed", "attempts_exhausted"
                row.save()
                return None
            row.status, row.lease_until = "running", now + timedelta(seconds=lease_seconds)
            row.attempts += 1
            row.save()
            return {**dto(row, JOB_FIELDS), "payload": row.payload}

    def finish(
        self, pk: str, status: str, result: dict | None = None, error_code: str = ""
    ) -> None:
        """Не отменяет пользовательскую отмену поздним результатом worker."""
        m.Job.objects.filter(pk=pk).exclude(status="cancelled").update(
            status=status,
            result=result or {},
            error_code=error_code,
            lease_until=None,
            updated_at=timezone.now(),
        )

    def retry_later(self, pk: str, delay: int, error_code: str) -> None:
        """Планирует ограниченный retry только явно идемпотентных задач."""
        m.Job.objects.filter(pk=pk).exclude(status="cancelled").update(
            status="queued",
            available_at=timezone.now() + timedelta(seconds=delay),
            published_at=None,
            lease_until=None,
            error_code=error_code,
        )

    def get(self, pk: str) -> dict:
        """Возвращает безопасный DTO без внутреннего payload."""
        return dto(get_record(m.Job, pk), JOB_FIELDS)

    def for_integration(self, actor: Actor, slug: str) -> list[dict]:
        """Ограниченная история административных проверок без payload и credentials."""
        query = m.Job.objects.filter(kind="integration_check", payload__slug=slug)
        if not actor.admin:
            query = query.filter(actor_id=actor.id)
        return [dto(row, JOB_FIELDS) for row in query.order_by("-created_at")[:3]]

    def for_candidate(self, actor: Actor, pk: str) -> list[dict]:
        """Выдаёт только авторские задания карточки; доступ к кандидату проверен use-case."""
        documents = m.Document.objects.filter(candidate_id=pk).values_list("id", flat=True)
        query = m.Job.objects.filter(
            Q(payload__candidate_id=pk)
            | Q(payload__document_id__in=[str(item) for item in documents])
        )
        if not actor.admin:
            query = query.filter(actor_id=actor.id)
        return [dto(row, JOB_FIELDS) for row in query.order_by("-created_at")[:50]]

    def document_jobs(self, document_ids):
        """Возвращает состояния только для заранее авторизованных материалов."""
        return {
            str(row.payload["document_id"]): dto(row, JOB_FIELDS)
            for row in m.Job.objects.filter(key__in=["document:" + str(i) for i in document_ids])
        }

    def document(self, pk: str) -> dict:
        """Читает внутренние метаданные для авторизующего application use-case."""
        return dto(get_record(m.Document, pk), RELATED["document"][1])

    def delivery(self, pk: str, lock: bool = False) -> dict:
        """Возвращает состояние доставки доверенному application-dispatcher."""
        return dto(
            get_record(m.Delivery, pk, lock=lock),
            "id key candidate_id recipient subject body document_ids status attempts sent_at error_code",
        )

    def create_delivery(
        self, values: dict, actor_id: str | None = None, retry_unattempted: bool = False
    ) -> dict:
        """Не создаёт вторую отправку для того же бизнес-события."""
        row, _ = m.Delivery.objects.get_or_create(
            key=values["key"],
            defaults={key: value for key, value in values.items() if key != "key"},
        )
        job = self.enqueue("email", {"delivery_id": str(row.id)}, "email:" + str(row.id), actor_id)
        if retry_unattempted and row.status == "queued" and row.attempts == 0:
            m.Job.objects.filter(pk=job["id"], status="failed").update(
                status="queued",
                attempts=0,
                available_at=timezone.now(),
                published_at=None,
                error_code="",
            )
        return self.delivery(str(row.id))

    def update_delivery(self, pk: str, values: dict) -> None:
        """Пишет технический код без SMTP exception текста, который может содержать credentials."""
        m.Delivery.objects.filter(pk=pk).update(**values, updated_at=timezone.now())

    def deliveries(self, candidate_id: str) -> list[dict]:
        """Показывает HR состояние приёма SMTP и попытки, без body и адресов вне карточки."""
        return [
            dto(row, "id subject status attempts sent_at error_code created_at")
            for row in m.Delivery.objects.filter(candidate_id=candidate_id).order_by("-created_at")
        ]

    def action(self, actor: Actor, pk: str, action: str) -> dict:
        """Разрешает автору отмену или повтор failed задач, кроме неопределённой SMTP-отправки."""
        with transaction.atomic():
            row = get_record(m.Job, pk, lock=True)
            if str(row.actor_id) != actor.id and not actor.admin:
                raise BusinessError("forbidden", "Задание другого пользователя недоступно.", 403)
            if action == "cancel" and row.kind != "email" and row.status in ("queued", "running"):
                row.status = "cancelled"
            elif action == "retry" and row.status == "failed" and row.kind != "email":
                row.status, row.attempts, row.published_at, row.error_code = "queued", 0, None, ""
                row.available_at = timezone.now()
            else:
                raise BusinessError(
                    "job_action", "Действие недоступно для этого состояния задания.", 409
                )
            row.save()
            return dto(row, JOB_FIELDS)
