# src/repositories/processing.py
"""Persistence результатов фоновых задач и выборок для напоминаний/внешних интеграций."""

from __future__ import annotations

import hashlib
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from accounts_app.models import User
from persistence_app import models as m
from repositories.common import dto, get_record
from repositories.recruitment import CANDIDATE_FIELDS, RELATED, VACANCY_FIELDS


class DjangoProcessingRepository:
    """Предоставляет workers DTO через application ports вместо ORM в задачах Celery."""

    def candidate(self, pk: str, lock: bool = False) -> dict:
        """Читает внутреннюю карточку; вызывать только по сохранённому доверенному job."""
        row = get_record(m.Candidate, pk, lock=lock)
        return {**dto(row, CANDIDATE_FIELDS), "deleted_at": row.deleted_at}

    def update_extraction(
        self, document_id: str, result: dict, candidate_values: dict | None = None
    ) -> None:
        """Сохраняет предложения AI отдельно от ручных полей."""
        document = get_record(m.Document, document_id)
        if not document.active:
            return
        document.extracted = result
        document.save(update_fields=["extracted", "updated_at"])
        if document.candidate_id and candidate_values:
            m.Candidate.objects.filter(pk=document.candidate_id, deleted_at__isnull=True).update(
                **candidate_values
            )

    def interview(self, pk: str) -> dict:
        """Возвращает встречу без пользовательской анкеты и материалов СБ."""
        row = get_record(m.Interview, pk)
        return {
            **dto(row, RELATED["interview"][1]),
            "candidate_email": row.candidate.email,
            "vacancy_id": str(row.candidate.vacancy_id),
            "interviewer_email": row.interviewer.email,
        }

    def calendar_ids(self, pk: str, external_ids: dict) -> None:
        """Сохраняет идентификаторы календарных ресурсов после реального ответа API."""
        m.Interview.objects.filter(pk=pk).update(external_ids=external_ids)

    def actor_email(self, actor_id: str) -> str:
        """Находит только адрес активного назначенного пользователя."""
        return (
            User.objects.filter(pk=actor_id, is_active=True).values_list("email", flat=True).first()
            or ""
        )

    def poll_vacancies(self) -> list[dict]:
        """Выдаёт только незакрытые вакансии с явной привязкой к HH."""
        return [
            dto(row, VACANCY_FIELDS)
            for row in m.Vacancy.objects.exclude(hh_vacancy_id="").exclude(status="closed")[:1000]
        ]

    def hh_candidate(self, external_id: str) -> dict | None:
        """Не создаёт второй отклик при повторном опросе API."""
        tombstone = "erased:" + hashlib.sha256(external_id.encode()).hexdigest()
        row = m.Candidate.objects.filter(
            Q(external_response_id=external_id) | Q(external_response_id=tombstone)
        ).first()
        return dto(row, CANDIDATE_FIELDS) if row else None

    def reminders(self) -> dict:
        """Ограниченные выборки фактически ожидающих событий без изменения состояний."""
        now, tomorrow = timezone.now(), timezone.now() + timedelta(days=1)
        return {
            "interviews": [
                dto(row, RELATED["interview"][1])
                for row in m.Interview.objects.filter(
                    status="scheduled", starts_at__gte=now, starts_at__lte=tomorrow
                )[:1000]
            ],
            "steps": [
                dto(row, "id assignee_id approval_id")
                for row in m.ApprovalStep.objects.filter(
                    status="ready", approval__status="pending"
                )[:1000]
            ],
            "checklist": [
                dto(row, "id hire_id assignee_id title deadline")
                for row in m.ChecklistItem.objects.filter(
                    completed_at__isnull=True, deadline__lte=now.date()
                )[:1000]
            ],
            "hires": [
                dto(row, "id candidate_id probation_end")
                for row in m.NewHire.objects.filter(
                    status__in=["preboarding", "working"],
                    probation_end__lte=tomorrow.date() + timedelta(days=6),
                )[:1000]
            ],
            "assignments": [
                dto(row, "id candidate_id deadline")
                for row in m.Assignment.objects.filter(status="sent", deadline__lte=tomorrow)[:1000]
            ],
        }

    def positions_for_embedding(self) -> list[dict]:
        """Берёт только названия ещё не векторизованных должностей, без персональных данных."""
        return [dto(row, "id name") for row in m.Position.objects.filter(embedding=[])[:100]]

    def position_embedding(self, pk: str, vector: list[float]) -> None:
        """Сохраняет вектор названия в собственной PostgreSQL без отдельной векторной БД."""
        m.Position.objects.filter(pk=pk).update(embedding=vector)

    def reserve_titles(self) -> list[dict]:
        """Выдаёт только позиции резерва для сопоставления названий должностей."""
        return [
            {
                "id": str(row.id),
                "title": row.original_vacancy.title,
                "position_id": str(row.original_vacancy.position_id)
                if row.original_vacancy.position_id
                else None,
                "vector": row.original_vacancy.position.embedding
                if row.original_vacancy.position
                else [],
            }
            for row in m.ReserveEntry.objects.filter(
                active=True, candidate__deleted_at__isnull=True
            ).select_related("original_vacancy__position")[:1000]
        ]

    def vacancy_embedding(self, vacancy_id: str) -> list[float]:
        """Возвращает вектор названия выбранной должности, без данных кандидатов."""
        position_id = (
            m.Vacancy.objects.filter(pk=vacancy_id).values_list("position_id", flat=True).first()
        )
        return (
            m.Position.objects.filter(pk=position_id).values_list("embedding", flat=True).first()
            or []
        )

    def active_hires(self) -> list[dict]:
        """Обновляет наступившие выходы и выбирает активный испытательный срок для напоминаний."""
        m.NewHire.objects.filter(
            status="preboarding",
            start_date__lte=timezone.localdate(),
            candidate__deleted_at__isnull=True,
        ).update(status="working")
        return [
            dto(row, "id candidate_id manager_id start_date probation_end")
            for row in m.NewHire.objects.filter(
                status="working", candidate__deleted_at__isnull=True
            )[:1000]
        ]

    def pending_personnel(self) -> int:
        """Считает кадровые события, ожидающие подтверждённого контракта 1С."""
        return m.PersonnelEvent.objects.filter(status="blocked").count()
