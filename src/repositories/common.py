# src/repositories/common.py
"""Общие ORM-адаптеры транзакций, аудита и безопасного преобразования DTO."""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from domain.common import Actor, BusinessError
from persistence_app.models import AuditEvent, Candidate, Vacancy


def primitive(value):
    """Преобразует даты и UUID в JSON-совместимые значения."""
    if isinstance(value, (UUID, datetime, date)):
        return value.isoformat() if hasattr(value, "isoformat") else str(value)
    return value


def dto(record, fields: str) -> dict:
    """Выдаёт только явно перечисленные поля; relation-объекты не покидают repository."""
    return {key: primitive(getattr(record, key)) for key in fields.split()}


def get_record(model, pk, *, lock: bool = False):
    """Получает строку с опциональной блокировкой или предметную ошибку."""
    try:
        query = model.objects.select_for_update() if lock else model.objects
        return query.get(pk=pk)
    except (model.DoesNotExist, ValidationError, ValueError):
        raise BusinessError("not_found", "Запись не найдена.", 404) from None


def vacancy_scope(actor: Actor):
    """Ограничивает чтение прямыми назначениями; новые пользователи не видят данные."""
    query = Vacancy.objects.all()
    if actor.allows("view_all"):
        return query
    if not actor.allows("view_assigned"):
        return query.none()
    return query.filter(
        Q(customer_id=actor.id)
        | Q(customer_employee__user__id=actor.id)
        | Q(hr_id=actor.id)
        | Q(candidates__interviews__interviewer_id=actor.id)
        | Q(candidates__approvals__steps__assignee_id=actor.id)
        | Q(candidates__newhire__manager_id=actor.id)
        | Q(candidates__newhire__mentor_id=actor.id)
        | Q(candidates__newhire__checklist__assignee_id=actor.id)
    ).distinct()


def assert_scope(actor: Actor, vacancy_id: str) -> None:
    """Проверяет доступ, не раскрывая существование чужой вакансии."""
    if not vacancy_scope(actor).filter(pk=vacancy_id).exists():
        raise BusinessError("not_found", "Вакансия не найдена или недоступна.", 404)


def candidate_scope(actor: Actor):
    """Назначение на одного кандидата не открывает анкеты остальных кандидатов вакансии."""
    query = Candidate.objects.filter(vacancy__in=vacancy_scope(actor), deleted_at__isnull=True)
    if actor.allows("view_all"):
        return query
    return query.filter(
        Q(vacancy__customer_id=actor.id)
        | Q(vacancy__customer_employee__user__id=actor.id)
        | Q(vacancy__hr_id=actor.id)
        | Q(interviews__interviewer_id=actor.id)
        | Q(approvals__steps__assignee_id=actor.id)
        | Q(newhire__manager_id=actor.id)
        | Q(newhire__mentor_id=actor.id)
        | Q(newhire__checklist__assignee_id=actor.id)
    ).distinct()


class DjangoUnitOfWork:
    """Адаптер атомарности PostgreSQL для application-границ."""

    def transaction(self):
        """Возвращает вложенный atomic с откатом исключений."""
        return transaction.atomic()


class DjangoAudit:
    """Append-only события; значения секретов сюда не передаются."""

    def record(
        self,
        actor_id,
        operation: str,
        object_id: str,
        vacancy_id=None,
        description="",
        changes=None,
    ) -> None:
        """Создаёт событие в той же транзакции, что и бизнес-изменение."""
        AuditEvent.objects.create(
            actor_id=actor_id,
            operation=operation,
            object_id=str(object_id),
            vacancy_id=vacancy_id,
            description=description[:500],
            changes=changes or {},
        )
