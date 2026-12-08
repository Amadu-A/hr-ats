# src/interface/templatetags/ats.py
"""Безопасные подписи состояний, словарные значения и русские даты для готовых DTO."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from django import template
from django.conf import settings

from domain.recruitment import CANDIDATE_STATES, VACANCY_STATES
from interface.forms import QUESTIONNAIRE_LABELS

register = template.Library()
LABELS = {
    "profile.duties": "Обязанности",
    "profile.requirements": "Требования",
    "profile.welcome": "Приветствуется",
    "profile.terms": "Условия",
    "profile.work_mode": "Формат профиля",
    "profile.location": "Место работы",
    "profile.schedule": "График",
    "profile.salary_matrix": "Матрица оплаты",
    "profile.ktu": "КТУ",
    "profile.overtime": "Переработки",
    "profile.soft_skills": "Личные качества",
    "profile.skills": "ЗУН",
    "employment_type": "Формат работы",
    "customer_employee_id": "Заказчик",
    "hr_id": "Ответственный HR",
    "status": "Статус",
    "route": "Маршрут",
    "test_task": "Тестовое задание",
    "it_template": "Комплектация IT",
    "manager": "Руководитель отдела",
    "group_manager": "Руководитель группы / заказчик",
    "other": "Другое",
    "executive": "Исполнительный директор",
    "economist": "Экономист",
    "role": "Роль",
    "document_ids": "Файлы",
    "days": "Дней",
    "criteria": "Критерии",
    "category": "Категория",
    "onsite_probation": "Офис на ИС",
    "onsite_after": "Офис после ИС",
    "remote_probation": "Удалённо на ИС",
    "remote_after": "Удалённо после ИС",
    **VACANCY_STATES,
    **CANDIDATE_STATES,
    "preview": "Снимок проверен, ожидается подтверждение",
    "pending": "Ожидает решения",
    "ready": "Готово к действию",
    "waiting": "Ожидает предыдущего шага",
    "approved": "Согласован",
    "rejected": "Отклонён",
    "skip": "Пропущен",
    "draft": "Черновик",
    "sent": "Отправлен",
    "signed": "Подписан",
    "completed": "Выполнено",
    "scheduled": "Назначено",
    "cancelled": "Отменено",
    "queued": "В очереди",
    "running": "Выполняется",
    "succeeded": "Завершено",
    "failed": "Ошибка",
    "uncertain": "Исход отправки не подтверждён",
    "sending": "Передаётся SMTP",
    "disabled": "Отключена",
    "not_configured": "Не настроена",
    "authorization_required": "Требуется авторизация",
    "unverified": "Не проверена",
    "connected": "Подключена",
    "connection_error": "Ошибка подключения",
    "preboarding": "Готовится к выходу",
    "working": "Испытательный срок",
    "internship": "Стажировка",
    "passed": "Испытательный срок пройден",
    "terminated": "Увольнение",
    "candidate": "Кандидат",
    "offer": "Оффер",
    "shift": "Бюджет вахты",
    "employment": "Трудоустройство",
    "probation": "Итог испытательного срока",
    "evaluated": "Оценено",
    "recommend": "Рекомендую",
    "reject": "Не рекомендую",
    "before": "До выхода",
    "day": "В день выхода",
    "after": "После выхода",
    "hr": "HR",
    "technical": "Профессиональное",
    "director": "Генеральный директор",
    "hard_general": "Hard skills: общие",
    "hard_position": "Hard skills: по должности",
    "values": "Ценности",
}


@register.filter
def label(value):
    """Переводит сохранённый код состояния в русскую подпись."""
    return LABELS.get(value, QUESTIONNAIRE_LABELS.get(value, value))


@register.filter
def item(value, key):
    """Читает значение словаря, не помечая пользовательский текст безопасным HTML."""
    return value.get(str(key), "") if isinstance(value, dict) else ""


@register.filter
def ru_date(value):
    """Показывает ISO DTO в рабочей временной зоне и формате ДД.ММ.ГГГГ."""
    if not value:
        return "—"
    try:
        date = datetime.fromisoformat(str(value))
        if date.tzinfo:
            date = date.astimezone(ZoneInfo(settings.TIME_ZONE))
        return date.strftime("%d.%m.%Y %H:%M" if "T" in str(value) else "%d.%m.%Y")
    except ValueError:
        return value


@register.filter
def counted(value, forms):
    """Выбирает русскую форму для одного, нескольких или многих объектов."""
    number = int(value or 0)
    endings = forms.split(",")
    last = abs(number) % 10
    index = 2 if 11 <= abs(number) % 100 <= 14 else 0 if last == 1 else 1 if 2 <= last <= 4 else 2
    return f"{number} {endings[index]}"


@register.filter
def lines(value):
    """Выводит список или прежний свободный текст без потери его содержания."""
    return "\n".join(map(str, value)) if isinstance(value, list) else value


@register.filter
def history_value(value):
    """Форматирует только разрешённые журналом поля, сохраняя прежние пустые значения."""
    if value is None or value == "" or value == [] or value == {}:
        return "—"
    if isinstance(value, list):
        return " · ".join(history_value(v) for v in value)
    if isinstance(value, dict):
        if "title" in value and "role" in value:
            who = value.get("assignee_id") or value.get("employee_id") or "не назначен"
            return f"{value['title']} · {label(value.get('role_name') or value['role'])} · исполнитель {who}"
        return ", ".join(f"{label(k)}: {history_value(v)}" for k, v in value.items())
    return label(str(value))


@register.filter
def local_input(value):
    """Форматирует UTC DTO для поля datetime-local в рабочей временной зоне."""
    if not value:
        return ""
    parsed = datetime.fromisoformat(str(value))
    return parsed.astimezone(ZoneInfo(settings.TIME_ZONE)).strftime("%Y-%m-%dT%H:%M")
