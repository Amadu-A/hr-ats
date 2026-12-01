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
    **VACANCY_STATES,
    **CANDIDATE_STATES,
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
def local_input(value):
    """Форматирует UTC DTO для поля datetime-local в рабочей временной зоне."""
    if not value:
        return ""
    parsed = datetime.fromisoformat(str(value))
    return parsed.astimezone(ZoneInfo(settings.TIME_ZONE)).strftime("%Y-%m-%dT%H:%M")
