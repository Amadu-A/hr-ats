# src/domain/vacancy.py
"""Единое представление формата работы, комплектов IT и изменений вакансии."""

from domain.common import BusinessError

WORK_MODES = {"office": "Офис", "remote": "Удалённо", "shift": "Вахта"}
IT_FIELDS = {
    "software": "ПО",
    "hardware": "Оборудование",
    "access": "Доступы",
    "network": "Сетевые ресурсы",
    "email": "Корпоративная почта",
    "domain": "Доменная учётная запись",
    "sim": "SIM",
}
SOURCES = (
    "hh.ru",
    "Рекомендация сотрудника",
    "Авито Работа",
    "Прямой отклик на сайте",
    "Другое",
)
PAY_FIELDS = {"salary", "salary_matrix", "ktu", "overtime", "shift_rates"}


def work_mode(value):
    """Проверяет код занятости и возвращает его русское название."""
    if value not in WORK_MODES:
        raise BusinessError("employment_type", "Выберите офис, удалённую работу или вахту.")
    return WORK_MODES[value]


def it_items(value):
    """Сохраняет прежнюю произвольную строку одним элементом до явного редактирования."""
    return value if isinstance(value, list) else [str(value)] if value else []


def audit_value(field, value):
    """Ограничивает вложенные поля журнала предметными значениями известных контрактов."""
    if field == "route" and isinstance(value, list):
        return [
            {
                k: v
                for k, v in step.items()
                if k
                in {"title", "kind", "role", "role_name", "required", "assignee_id", "employee_id"}
            }
            for step in value
        ]
    if field == "test_task" and isinstance(value, dict):
        return {k: v for k, v in value.items() if k in {"days", "criteria", "document_ids"}}
    if field == "it_template" and isinstance(value, dict):
        return {
            IT_FIELDS[k]: it_items(v)
            if k in ("hardware", "software")
            else f"Позиций: {len(it_items(v))}"
            for k, v in value.items()
            if k in IT_FIELDS
        }
    return value


def vacancy_changes(previous, data):
    """Сохраняет читаемые изменения без копий персональных документов и свободных комментариев."""
    changes = {}
    for field, after in data.items():
        before = previous.get(field)
        if before == after or field == "route_version":
            continue
        if field == "profile":
            changes.update(
                {
                    "profile." + k: {"old": before.get(k), "new": v}
                    for k, v in after.items()
                    if v != before.get(k)
                    and not (v in ("", None, [], {}) and before.get(k) in ("", None, [], {}))
                    and k
                    in {
                        "work_mode",
                        "schedule",
                        "location",
                        "duties",
                        "requirements",
                        "terms",
                        "welcome",
                        "soft_skills",
                        "skills",
                        *PAY_FIELDS,
                    }
                }
            )
        elif field == "employment_type":
            changes[field] = {
                "old": WORK_MODES.get(before, before),
                "new": WORK_MODES.get(after, after),
            }
        elif field in {
            "route",
            "it_template",
            "test_task",
            "customer_employee_id",
            "hr_id",
            "status",
        }:
            changes[field] = {"old": audit_value(field, before), "new": audit_value(field, after)}
        else:
            changes[field] = {"old": "Прежнее значение", "new": "Обновлено"}
    return changes
