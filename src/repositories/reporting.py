# src/repositories/reporting.py
"""SQL-агрегации фактической воронки с фильтрами и областью видимости пользователя."""

from __future__ import annotations

from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F

from repositories.common import candidate_scope, vacancy_scope


class DjangoReportingRepository:
    """Аналитика не строится по демонстрационным значениям и не оценивает людей."""

    def statistics(self, actor, filters: dict) -> dict:
        """Считает вакансии, фактически достигнутые этапы и длительность закрытых заявок."""
        vacancies = vacancy_scope(actor)
        if filters.get("unit_id"):
            vacancies = vacancies.filter(unit_id=filters["unit_id"])
        if filters.get("vacancy_id"):
            vacancies = vacancies.filter(pk=filters["vacancy_id"])
        for key, lookup in (("from", "created_at__date__gte"), ("to", "created_at__date__lte")):
            if filters.get(key):
                vacancies = vacancies.filter(**{lookup: filters[key]})
        candidates = candidate_scope(actor).filter(vacancy__in=vacancies)
        reached = {
            "response": candidates.count(),
            "interview": candidates.filter(interviews__isnull=False).distinct().count(),
            "approval": candidates.filter(approvals__kind="candidate").distinct().count(),
            "offer": candidates.filter(offer__isnull=False).distinct().count(),
            "start": candidates.filter(offer__signed_at__isnull=False).distinct().count(),
        }
        average = vacancies.filter(closed_at__isnull=False).aggregate(
            value=Avg(
                ExpressionWrapper(F("closed_at") - F("created_at"), output_field=DurationField())
            )
        )["value"]
        return {
            "vacancies": list(
                vacancies.values("status")
                .annotate(count=Count("id", distinct=True))
                .order_by("status")
            ),
            "candidates": list(
                candidates.values("status").annotate(count=Count("id")).order_by("status")
            ),
            "reached": reached,
            "average_close_days": round(average.total_seconds() / 86400, 1) if average else None,
            "pending_approvals": candidates.filter(approvals__status="pending")
            .values("approvals__id")
            .distinct()
            .count(),
        }
