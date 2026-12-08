# src/domain/directory.py
"""Единый перечень справочников и чистая проверка версионируемых шаблонов."""

from domain.common import BusinessError
from domain.recruitment import money, validate_route

DIRECTORY_LABELS = {
    "reasons": "Причины",
    "units": "Подразделения",
    "positions": "Должности и профили",
    "employees": "Сотрудники",
    "offices": "Офисы и графики",
    "soft_skills": "Soft skills",
    "skills": "ЗУН",
    "questions": "Вопросы",
    "salary": "Зарплатная матрица",
    "shift_rates": "Ставки вахты",
    "routes": "Маршруты",
    "stop_factors": "Стоп-факторы",
    "it_templates": "Шаблоны IT-заявок",
    "offer_templates": "Шаблоны офферов",
    "email_templates": "Шаблоны писем",
    "checklists": "Чек-листы",
}


def validate_template(kind: str, values: dict) -> None:
    """Проверяет формат каталога одинаково при ручном сохранении и Excel-импорте."""
    if kind not in DIRECTORY_LABELS:
        raise BusinessError("directory_kind", "Неизвестный справочник.", 404)
    data = values.get("data", {})
    if not isinstance(data, dict):
        raise BusinessError(
            "directory_data", "Значения справочника должны быть структурированными."
        )
    if kind == "routes":
        validate_route(data.get("route", []), template=True)
    if kind == "positions" and values.get("route"):
        validate_route(values["route"], template=True)
    if kind in ("salary", "shift_rates"):
        for key, value in data.items():
            if key in (
                "rate",
                "onsite_probation",
                "onsite_after",
                "remote_probation",
                "remote_after",
            ):
                money(value)
    if kind == "checklists":
        for item in data.get("items", []):
            if (
                not item.get("key")
                or not item.get("title")
                or item.get("phase", "before") not in ("before", "day", "after")
            ):
                raise BusinessError(
                    "checklist_template", "У каждого пункта нужны ключ, название и корректный этап."
                )
