# src/application/integrations.py
"""Управление настройками интеграций с отдельным секретным контуром и безопасным UI DTO."""

from __future__ import annotations

from urllib.parse import urlencode

from pydantic import SecretStr, ValidationError

from application.integration_schema import (
    FIELD_LABELS,
    REQUIRED_FIELDS,
    SCHEMAS,
    SECRET_FIELDS,
    TITLES,
)
from core.timing import timed
from domain.common import Actor, BusinessError

OAUTH_ENDPOINTS = {
    "hh": "https://hh.ru/oauth/authorize",
    "google_calendar": "https://accounts.google.com/o/oauth2/v2/auth",
}


class IntegrationService:
    """Проверяет типы и адреса; ciphertext покидает этот сервис только для доверенных адаптеров."""

    def __init__(self, repository, cipher, jobs, uow, audit, network_policy, oauth_client):
        """Внедряет хранилище, шифрование и ограниченную сетевую политику."""
        self.repository, self.cipher, self.jobs = repository, cipher, jobs
        self.uow, self.audit, self.network_policy, self.oauth_client = (
            uow,
            audit,
            network_policy,
            oauth_client,
        )

    def runtime(self, slug: str) -> tuple[dict, dict]:
        """Расшифровывает секреты только для серверной операции, без process-cache."""
        if slug not in SCHEMAS:
            raise BusinessError("integration_slug", "Неизвестная интеграция.", 404)
        row = self.repository.get(slug)
        return row["config"], self.cipher.decrypt(row["ciphertext"]) if row["ciphertext"] else {}

    def public(self, actor: Actor, slug: str) -> dict:
        """Возвращает значения формы, маски и реальное состояние без сохранённых секретов."""
        actor.require("configure")
        row = self.repository.get(slug)
        config, secrets = self.runtime(slug)
        model = SCHEMAS[slug](**config)
        missing = [
            key
            for key in REQUIRED_FIELDS[slug]
            if not (secrets.get(key) if key in SECRET_FIELDS else config.get(key))
        ]
        state = (
            "disabled"
            if not config.get("enabled")
            else "not_configured"
            if missing
            else row["status"]
        )
        if (
            not missing
            and slug in ("hh", "google_calendar")
            and config.get("enabled")
            and not secrets.get("access_token")
        ):
            state = "authorization_required"
        fields = []
        for key, _field in SCHEMAS[slug].model_fields.items():
            value = getattr(model, key)
            secret = key in SECRET_FIELDS
            fields.append(
                {
                    "key": key,
                    "label": FIELD_LABELS.get(key, key),
                    "value": "" if secret else value,
                    "secret": secret,
                    "has_secret": bool(secrets.get(key)) if secret else False,
                    "type": "password"
                    if secret
                    else "checkbox"
                    if isinstance(value, bool)
                    else "number"
                    if isinstance(value, int)
                    else "text",
                }
            )
        return {
            "slug": slug,
            "title": TITLES[slug],
            "fields": fields,
            "status": state,
            "missing": missing,
            "last_checked_at": row["last_checked_at"],
            "error_code": row["error_code"],
            "oauth": slug in OAUTH_ENDPOINTS,
            "oauth_endpoint": OAUTH_ENDPOINTS.get(slug, ""),
            "authorized": bool(secrets.get("access_token")),
            "operator": self.network_policy.description(slug),
            "jobs": self.jobs.for_integration(actor, slug),
            "directory_state": row.get("directory_state", {}) if slug == "onec" else {},
        }

    def list(self, actor: Actor) -> list[dict]:
        """Формирует таблицу всех интеграций только для администратора."""
        actor.require("configure")
        return [self.public(actor, slug) for slug in SCHEMAS]

    @timed("integration_save")
    def save(self, actor: Actor, slug: str, values: dict, clear: list[str] | None = None) -> dict:
        """Пустое секретное поле сохраняет прежнее значение; очистка является явной командой."""
        actor.require("configure")
        if slug not in SCHEMAS:
            raise BusinessError("integration_slug", "Неизвестная интеграция.", 404)
        with self.uow.transaction():
            self.repository.get(slug, lock=True)
            previous, secrets = self.runtime(slug)
            data = {
                **previous,
                **{key: value for key, value in values.items() if key not in SECRET_FIELDS},
            }
            for key in SECRET_FIELDS & SCHEMAS[slug].model_fields.keys():
                if key in (clear or []):
                    secrets.pop(key, None)
                elif values.get(key):
                    secrets[key] = str(values[key])
                data[key] = secrets.get(key, "")
            try:
                model = SCHEMAS[slug](**data)
            except ValidationError as error:
                raise BusinessError(
                    "integration_validation",
                    "Проверьте тип и диапазон полей: "
                    + ", ".join(str(item["loc"][0]) for item in error.errors(include_input=False)),
                ) from None
            config = {
                key: value
                for key, value in model.model_dump().items()
                if not isinstance(value, SecretStr)
            }
            self.network_policy.validate(slug, config)
            if slug in ("hh", "google_calendar") and any(
                previous.get(key) != config.get(key) for key in ("client_id", "redirect_uri")
            ):
                secrets = {
                    key: value
                    for key, value in secrets.items()
                    if key not in ("access_token", "refresh_token", "expires_at")
                }
            self.repository.save(slug, config, self.cipher.encrypt(secrets))
            self.audit.record(
                actor.id,
                "integration_saved",
                slug,
                description="Изменены настройки интеграции без записи секретных значений.",
            )
        return self.public(actor, slug)

    def check(self, actor: Actor, slug: str, *, test_email: bool = False) -> dict:
        """Создаёт фоновую проверку; заполненная форма ещё не означает подключение."""
        actor.require("configure")
        self.public(actor, slug)
        from uuid import uuid4

        return self.jobs.enqueue(
            "integration_check",
            {"slug": slug, "test_email": test_email},
            "check:" + str(uuid4()),
            actor.id,
        )

    def authorization_url(self, actor: Actor, slug: str, state: str) -> str:
        """Формирует адрес авторизации выбранного провайдера с одноразовым state."""
        actor.require("configure")
        if slug not in OAUTH_ENDPOINTS:
            raise BusinessError("oauth_slug", "OAuth недоступен для этой интеграции.")
        public = self.public(actor, slug)
        if public["missing"]:
            labels = ", ".join(FIELD_LABELS[key] for key in public["missing"])
            raise BusinessError("oauth_config", f"Сначала заполните и сохраните поля {labels}.")
        config, _ = self.runtime(slug)
        params = {
            "response_type": "code",
            "client_id": config["client_id"],
            "redirect_uri": config["redirect_uri"],
            "state": state,
        }
        if slug == "google_calendar":
            params.update(
                scope="https://www.googleapis.com/auth/calendar.events https://www.googleapis.com/auth/calendar.calendarlist.readonly",
                access_type="offline",
                prompt="consent",
            )
        return OAUTH_ENDPOINTS[slug] + "?" + urlencode(params)

    @timed("oauth_callback")
    def authorize(self, actor: Actor, slug: str, code: str) -> None:
        """Обменивает проверенный transport-state код и шифрует токены на сервере."""
        actor.require("configure")
        config, secrets = self.runtime(slug)
        tokens = self.oauth_client.exchange(slug, config, secrets, code)
        with self.uow.transaction():
            self.repository.get(slug, lock=True)
            current, secrets = self.runtime(slug)
            secrets.update(tokens)
            self.repository.save(slug, current, self.cipher.encrypt(secrets), "unverified")
            self.audit.record(
                actor.id,
                "oauth_authorized",
                slug,
                description="Сохранены зашифрованные OAuth-токены.",
            )

    def disconnect(self, actor: Actor, slug: str) -> dict:
        """Локально отключает OAuth и очищает токены; повторный bootstrap их не восстановит."""
        actor.require("configure")
        with self.uow.transaction():
            self.repository.get(slug, lock=True)
            config, secrets = self.runtime(slug)
            for key in ("access_token", "refresh_token", "expires_at"):
                secrets.pop(key, None)
            config["enabled"] = False
            self.repository.save(slug, config, self.cipher.encrypt(secrets), "disabled")
            self.audit.record(actor.id, "oauth_disconnected", slug)
        return self.public(actor, slug)
