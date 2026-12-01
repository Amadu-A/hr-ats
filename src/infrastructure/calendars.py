# src/infrastructure/calendars.py
"""Независимые ICS и минимальные события Google/Яндекс без анкет и отчётов кандидатов."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

import caldav
from icalendar import Alarm, Calendar, Event

from domain.common import BusinessError


def interview_ics(interview: dict, timezone_name: str) -> bytes:
    """Стабильный UID и напоминание за сутки работают без внешних календарных credentials."""
    calendar, event, alarm = Calendar(), Event(), Alarm()
    calendar.add("prodid", "-//Нео-Терм//HR ATS//RU")
    calendar.add("version", "2.0")
    calendar.add("method", "CANCEL" if interview["status"] == "cancelled" else "REQUEST")
    event.add("uid", interview["id"] + "@hr-ats")
    event.add("dtstamp", datetime.now(UTC))
    event.add(
        "dtstart",
        datetime.fromisoformat(interview["starts_at"]).astimezone(ZoneInfo(timezone_name)),
    )
    event.add(
        "dtend", datetime.fromisoformat(interview["ends_at"]).astimezone(ZoneInfo(timezone_name))
    )
    event.add("summary", "Собеседование · Нео-Терм")
    event.add("status", "CANCELLED" if interview["status"] == "cancelled" else "CONFIRMED")
    event.add("sequence", int(interview.get("sequence", 0)))
    alarm.add("action", "DISPLAY")
    alarm.add("description", "Напоминание о собеседовании")
    alarm.add("trigger", -timedelta(days=1))
    event.add_component(alarm)
    calendar.add_component(event)
    return calendar.to_ical()


class CalendarAdapter:
    """Повторное обновление использует один UUID события; создание не дублируется."""

    def __init__(self, http, policy, timezone_name: str):
        """Получает фиксированные URLs и операторскую сетевую политику."""
        self.http, self.policy, self.timezone_name = http, policy, timezone_name

    def google_calendars(self, token: str) -> list[dict]:
        """Возвращает доступные календари после OAuth-авторизации."""
        result = self.http.request(
            "GET",
            "https://www.googleapis.com/calendar/v3/users/me/calendarList",
            headers={"Authorization": "Bearer " + token},
        ).json()
        return [
            {"id": row["id"], "name": row.get("summary", row["id"])}
            for row in result.get("items", [])
        ]

    def google(self, config: dict, token: str, interview: dict) -> str:
        """Создаёт или заменяет событие по детерминированному ID; отмена также идемпотентна."""
        event_id = interview["id"].replace("-", "")
        base = (
            "https://www.googleapis.com/calendar/v3/calendars/"
            + quote(config["calendar_id"], safe="")
            + "/events"
        )
        headers = {"Authorization": "Bearer " + token}
        payload = {
            "id": event_id,
            "summary": "Собеседование · Нео-Терм",
            "start": {"dateTime": interview["starts_at"], "timeZone": self.timezone_name},
            "end": {"dateTime": interview["ends_at"], "timeZone": self.timezone_name},
            "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 1440}]},
            "status": "cancelled" if interview["status"] == "cancelled" else "confirmed",
        }
        try:
            self.http.request("PUT", base + "/" + event_id, headers=headers, json=payload)
        except BusinessError as error:
            if error.code != "external_http_404":
                raise
            if interview["status"] != "cancelled":
                try:
                    self.http.request("POST", base, headers=headers, json=payload)
                except BusinessError as conflict:
                    if conflict.code != "external_http_409":
                        raise
                    self.http.request("PUT", base + "/" + event_id, headers=headers, json=payload)
        return event_id

    def yandex_calendars(self, config: dict, secrets: dict) -> list:
        """Проверяет CalDAV principal на фиксированном домене Яндекса."""
        self.policy.assert_public_host("caldav.yandex.ru")
        client = caldav.DAVClient(
            url="https://caldav.yandex.ru",
            username=config["username"],
            password=secrets["app_password"],
            timeout=30,
        )
        calendars = client.principal().calendars()
        if any(
            urlsplit(str(calendar.url)).hostname != "caldav.yandex.ru" for calendar in calendars
        ):
            raise BusinessError("caldav_host", "CalDAV вернул неподтверждённый адрес.", 502)
        return calendars

    def yandex(self, config: dict, secrets: dict, interview: dict) -> str:
        """Сохраняет один ресурс с UID встречи; отменённое событие остаётся CANCELLED."""
        calendars = self.yandex_calendars(config, secrets)
        calendar = next((item for item in calendars if str(item.id) == config["calendar_id"]), None)
        if not calendar:
            raise BusinessError("calendar_selection", "Выберите доступный календарь Яндекса.", 409)
        event = calendar.save_event(
            interview_ics(interview, self.timezone_name), no_overwrite=False
        )
        return str(event.id)
