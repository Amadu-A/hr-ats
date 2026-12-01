# src/application/reporting.py
"""Права на аналитику, PDF согласования и поиск резерва по названиям должностей."""

from __future__ import annotations

import math

from domain.common import Actor, BusinessError
from domain.recruitment import CANDIDATE_STATES, VACANCY_STATES


class ReportingService:
    """Готовит ограниченные DTO; embedding сопоставляет должности, не пригодность кандидатов."""

    def __init__(
        self, repository, recruitment, workflow, renderer, processing, workflow_repository
    ):
        """Получает агрегаты и безопасные сервисы чтения в composition root."""
        self.repository, self.recruitment, self.workflow = repository, recruitment, workflow
        self.renderer, self.processing, self.workflow_repository = (
            renderer,
            processing,
            workflow_repository,
        )

    def statistics(self, actor: Actor, filters: dict) -> dict:
        """Вычисляет конверсию только из достигнутых этапов доступных вакансий."""
        if not (actor.allows("view_all") or actor.allows("view_assigned")):
            raise BusinessError("forbidden", "Нет доступа к аналитике.", 403)
        result = self.repository.statistics(actor, filters)
        for key, labels in (("vacancies", VACANCY_STATES), ("candidates", CANDIDATE_STATES)):
            for row in result[key]:
                row["label"] = labels.get(row["status"], row["status"])
        previous = None
        result["funnel"] = []
        for state, count in result["reached"].items():
            result["funnel"].append(
                {
                    "label": CANDIDATE_STATES[state],
                    "count": count,
                    "conversion": round(count / previous * 100, 1) if previous else None,
                }
            )
            previous = count
        return result

    def approval_pdf(self, actor: Actor, candidate_id: str) -> bytes:
        """Использует уже отредактированную по правам карточку, включая ограничение зарплат и СБ."""
        candidate = self.recruitment.candidate(actor, candidate_id)
        processes = self.workflow.candidate_processes(actor, candidate_id)
        rows = [
            ("Кандидат", candidate["full_name"]),
            ("Вакансия", candidate["vacancy"]["title"]),
            ("Анкета заполнена", str(candidate["completeness"]) + "%"),
        ]
        rows.extend((key, str(value)) for key, value in candidate["questionnaire"].items())
        rows.extend(
            ("Мнение интервьюера", f"{item['decision']}: {item['comment']}")
            for item in candidate["opinions"]
        )
        rows.extend(("Оценки интервьюера", str(item["scores"])) for item in candidate["interviews"])
        rows.extend(
            ("Согласование: " + item["kind"], item["status"]) for item in processes["approvals"]
        )
        rows.extend(("Блокер", item) for item in candidate["blockers"])
        if actor.allows("view_screening"):
            rows.append(
                (
                    "Проверка СБ",
                    "Подтверждена HR"
                    if candidate.get("screening_confirmed")
                    else "Не подтверждена",
                )
            )
        return self.renderer.render("Карточка согласования · Нео-Терм", rows, "pdf")

    def reserve_matches(
        self, actor: Actor, vacancy_id: str, vector: list[float] | None = None
    ) -> list[dict]:
        """Выдаёт доступные записи резерва по сходству названий, без рейтингов людей."""
        actor.require("recruit")
        vacancy = self.recruitment.repository.vacancy(actor, vacancy_id)
        vector = vector or self.processing.vacancy_embedding(vacancy_id)
        available = {row["id"]: row for row in self.workflow_repository.reserve(actor)}
        result = []
        for title in self.processing.reserve_titles():
            if title["id"] not in available:
                continue
            exact = title["title"].casefold().strip() == vacancy["title"].casefold().strip()
            similarity = None
            other = title["vector"]
            if vector and other and len(vector) == len(other):
                norm = math.sqrt(
                    sum(value * value for value in vector) * sum(value * value for value in other)
                )
                similarity = (
                    sum(a * b for a, b in zip(vector, other, strict=True)) / norm if norm else 0
                )
            if exact or similarity is not None and similarity >= 0.75:
                result.append(
                    {
                        **available[title["id"]],
                        "title_match": "Точное название" if exact else "Похожее название должности",
                    }
                )
        return result[:50]
