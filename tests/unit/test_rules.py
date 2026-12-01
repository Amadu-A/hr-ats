# tests/unit/test_rules.py
"""Минимальные проверки порогов анкеты, маршрутов и точных денежных расчётов."""

from decimal import Decimal

import pytest

from domain.common import Actor, BusinessError
from domain.recruitment import (
    QUESTIONNAIRE_FIELDS,
    completeness,
    money,
    shift_budget,
    validate_route,
)


def test_questionnaire_threshold_and_negative_answers():
    """Порог 70% пересекается на 13 из 18 полей; «нет», False и ноль считаются ответами."""
    values = dict.fromkeys(QUESTIONNAIRE_FIELDS[:12], False)
    assert completeness(values) == 66
    values[QUESTIONNAIRE_FIELDS[12]] = 0
    assert completeness(values) == 72
    assert completeness(dict.fromkeys(QUESTIONNAIRE_FIELDS, "нет")) == 100


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-1", "1000000001", "не сумма"])
def test_invalid_money(value):
    """Невалидные и бесконечные суммы не попадают в денежный расчёт."""
    with pytest.raises(BusinessError):
        money(value)


def test_decimal_shift_budget():
    """Дробная ставка считается без потери копеек и с определённой длительностью вахты."""
    result = shift_budget(
        {
            "start": "2026-01-01",
            "end": "2026-01-31",
            "hours": 160,
            "rate": "123.45",
            "tickets_in": "500.55",
            "tickets_out": "500.55",
            "housing": "1000.10",
            "allowances": "10.01",
        }
    )
    assert result == {"days": 30, "monthly": "19752.00", "extra": "2011.21", "total": "21763.21"}
    assert money("0") == Decimal("0.00")


def test_route_requires_named_final_director():
    """Пустой маршрут и финал без обязательного ГД отвергаются."""
    for steps in ([], [{"title": "Этап", "assignee_id": "user", "role": "manager"}]):
        with pytest.raises(BusinessError):
            validate_route(steps)
    assert validate_route(
        [{"title": "ГД", "assignee_id": "user", "role": "director", "required": True}]
    )


def test_default_permissions_are_denied():
    """Новая учётная запись не получает доступ к данным по умолчанию."""
    with pytest.raises(BusinessError, match="Недостаточно прав"):
        Actor("synthetic-user").require("recruit")
