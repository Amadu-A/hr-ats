# src/core/seed.py
"""Однократный типизированный импорт прикладных настроек из layered env в PostgreSQL."""

from __future__ import annotations

from pydantic import Field, SecretStr, create_model
from pydantic_settings import BaseSettings, SettingsConfigDict

from application.integration_schema import SCHEMAS
from core.config import ROOT


class LegacySMTPFlags(BaseSettings):
    """Поддерживает исходные SMTP_USE_SSL/TLS и общие флаги уведомлений без двойного режима."""

    model_config = SettingsConfigDict(
        env_file=(ROOT / ".env.example", ROOT / ".env"), extra="ignore", hide_input_in_errors=True
    )
    smtp_use_ssl: bool = True
    smtp_use_tls: bool = False
    notifications_enabled: bool = True
    email_notifications_enabled: bool = True
    email_test_mode: bool = True
    email_test_recipient: str = ""


def seed_integrations(repository, cipher, env_files=None) -> int:
    """Создаёт только отсутствующие строки; намеренно очищенная администратором запись сохраняется."""
    count = 0
    paths = (ROOT / ".env.example", ROOT / ".env") if env_files is None else env_files
    for slug, schema in SCHEMAS.items():
        env_type = create_model(
            "Seed" + slug.title().replace("_", ""),
            __base__=BaseSettings,
            __config__=SettingsConfigDict(
                env_file=paths,
                env_prefix=slug.upper() + "_",
                extra="ignore",
                hide_input_in_errors=True,
            ),
            **{
                name: (
                    field.annotation,
                    Field(
                        default=field.default,
                        validation_alias=(slug.upper() + "_ID")
                        if name == "calendar_id"
                        else "KONTUR_API_BASE_URL"
                        if slug == "kontur" and name == "base_url"
                        else None,
                    ),
                )
                for name, field in schema.model_fields.items()
            },
        )
        values = env_type().model_dump()
        if slug == "smtp":
            flags = LegacySMTPFlags(_env_file=paths)
            if flags.smtp_use_ssl and flags.smtp_use_tls:
                raise ValueError("SMTP_USE_SSL и SMTP_USE_TLS не могут быть включены одновременно")
            values.update(
                encryption="ssl" if flags.smtp_use_ssl else "starttls",
                notifications_enabled=flags.notifications_enabled,
                email_notifications_enabled=flags.email_notifications_enabled,
                test_mode=flags.email_test_mode,
                test_recipient=flags.email_test_recipient,
            )
        validated = schema(**values).model_dump()
        secrets = {
            name: value.get_secret_value()
            for name, value in validated.items()
            if isinstance(value, SecretStr) and value.get_secret_value()
        }
        config = {
            name: value for name, value in validated.items() if not isinstance(value, SecretStr)
        }
        count += int(repository.initialize(slug, config, cipher.encrypt(secrets)))
    return count
