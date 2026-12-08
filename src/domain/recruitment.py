# src/domain/recruitment.py
"""Чистые правила анкеты, маршрутов, состояний и денежных расчётов."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from domain.common import BusinessError

QUESTIONNAIRE_FIELDS = (
    "full_name",
    "phone",
    "email",
    "current_position",
    "employer",
    "education",
    "desired_income",
    "work_mode",
    "notice_period",
    "internship",
    "travel",
    "tickets",
    "housing",
    "hobbies",
    "achievements",
    "leaving_reason",
    "relatives",
    "entrepreneurship",
)
VACANCY_STATES = {
    "new": "Новая заявка",
    "recruiting": "Подбор",
    "approval": "Согласование",
    "offer": "Оффер",
    "closed": "Закрыта",
}
CANDIDATE_STATES = {
    "response": "Отклик",
    "interview": "Собеседование",
    "approval": "Согласование",
    "offer": "Оффер",
    "start": "Выход",
    "rejected": "Отклонён",
    "reserve": "В резерве",
}


def completeness(questionnaire: dict) -> int:
    """Считает 18 документированных полей; False и ноль являются заполненным ответом."""
    return (
        sum(questionnaire.get(key) not in (None, "", []) for key in QUESTIONNAIRE_FIELDS)
        * 100
        // len(QUESTIONNAIRE_FIELDS)
    )


def validate_route(
    steps: list[dict], *, final_director: bool = True, template: bool = False
) -> list[dict]:
    """Проверяет непустой маршрут с конкретными исполнителями и обязательным финалом ГД."""
    if not steps or len(steps) > 30:
        raise BusinessError("route_empty", "Укажите от 1 до 30 шагов маршрута.")
    for step in steps:
        if (not template and not step.get("assignee_id")) or not str(step.get("title", "")).strip():
            raise BusinessError(
                "route_assignee",
                "Для запуска каждого шага укажите действие и назначьте активного пользователя.",
            )
        if step.get("kind", "approval") not in ("interview", "approval", "preapproval"):
            raise BusinessError("route_kind", "Неизвестный тип шага.")
    if final_director and (
        steps[-1].get("role") != "director"
        or steps[-1].get("kind", "approval") != "approval"
        or not steps[-1].get("required", True)
    ):
        raise BusinessError(
            "director_required", "Последний обязательный шаг — утверждение генеральным директором."
        )
    return steps


def approval_blockers(
    candidate: dict, interviews: list[dict], opinions: list[dict], route: list[dict]
) -> list[str]:
    """Возвращает проверяемые человеком препятствия; никогда не принимает решение о найме."""
    blockers = []
    if completeness(candidate["questionnaire"]) < 70:
        blockers.append("Анкета заполнена менее чем на 70%")
    if not any(item["kind"] == "hr" and item["status"] == "completed" for item in interviews):
        blockers.append("Не завершено HR-собеседование")
    required = {
        str(step.get("assignee_id") or "")
        for step in route
        if step.get("kind") == "interview" and step.get("required", True)
    }
    if required - {str(item["author_id"]) for item in opinions if item.get("comment")}:
        blockers.append("Не получены обязательные мнения интервьюеров")
    if candidate.get("stop_factors") and not candidate.get("stop_explanation", "").strip():
        blockers.append("Нет пояснения HR к выявленным стоп-факторам")
    if candidate.get("screening_required") and not candidate.get("screening_confirmed"):
        blockers.append("Обязательный отчёт СБ не проверен HR")
    return blockers


def money(value) -> Decimal:
    """Принимает конечную неотрицательную сумму с точностью до копеек."""
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0 or amount > Decimal("1000000000"):
            raise ValueError
        return amount.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise BusinessError("invalid_money", "Укажите неотрицательную денежную сумму.") from None


def shift_budget(values: dict) -> dict:
    """Считает месячную оплату и стоимость вахты через Decimal; даты задают длительность."""
    from datetime import date

    try:
        days = (date.fromisoformat(values["end"]) - date.fromisoformat(values["start"])).days
        hours = int(values["hours"])
        if not 1 <= days <= 366 or not 1 <= hours <= 744:
            raise ValueError
    except (KeyError, ValueError, TypeError):
        raise BusinessError("budget_dates", "Проверьте даты вахты и число часов (1–744).") from None
    monthly = money(values.get("rate", 0)) * hours
    extra = sum(
        (
            money(values.get(key, 0))
            for key in ("tickets_in", "tickets_out", "housing", "allowances")
        ),
        Decimal(0),
    )
    total = (monthly * Decimal(days) / Decimal(30) + extra).quantize(Decimal("0.01"))
    return {"days": days, "monthly": str(monthly), "extra": str(extra), "total": str(total)}
