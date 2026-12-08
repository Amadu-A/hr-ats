# src/application/integration_schema.py
"""Типизированные прикладные настройки; каждый вид интеграции имеет явную схему и секреты."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator


class IntegrationConfig(BaseModel):
    """Общая валидация формы без попадания введённых секретов в ошибки."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    enabled: bool = False


class SMTPConfig(IntegrationConfig):
    """Параметры SMTP и принудительного безопасного тестового получателя."""

    host: str = "smtp.mail.ru"
    port: int = Field(default=465, ge=1, le=65535)
    username: str = ""
    password: SecretStr = SecretStr("")
    from_address: str = ""
    from_name: str = "Нео-Терм | HR"
    encryption: str = "ssl"
    timeout_seconds: int = Field(default=30, ge=3, le=120)
    notifications_enabled: bool = True
    email_notifications_enabled: bool = True
    test_mode: bool = True
    test_recipient: str = ""

    @model_validator(mode="after")
    def encryption_mode(self):
        """Не допускает одновременные SSL и STARTTLS или передачу пароля открытым текстом."""
        if self.encryption not in ("ssl", "starttls"):
            raise ValueError("Выберите SSL/TLS или STARTTLS")
        return self


class DoclingConfig(IntegrationConfig):
    """Ключ Docling хранится отдельно; адрес управляется только оператором."""

    enabled: bool = True
    api_key: SecretStr = SecretStr("")


class HHConfig(IntegrationConfig):
    """Официальный API работодателя и конфиденциальные OAuth credentials."""

    client_id: str = ""
    client_secret: SecretStr = SecretStr("")
    redirect_uri: str = ""
    employer_id: str = ""
    user_agent: str = "hr-ats/1.0"
    timeout_seconds: int = Field(default=30, ge=3, le=120)


class KonturConfig(IntegrationConfig):
    """Реквизиты проверки физических лиц; без подтверждённого контракта сетевой запрос запрещён."""

    base_url: str = ""
    api_key: SecretStr = SecretStr("")
    timeout_seconds: int = Field(default=60, ge=3, le=120)


class OneCConfig(IntegrationConfig):
    """Credentials 1С; подтверждение кадрового контракта не задаётся пользовательской формой."""

    directory_url: str = ""
    directory_interval_hours: int = Field(default=0, ge=0, le=720)
    base_url: str = ""
    username: str = ""
    password: SecretStr = SecretStr("")
    timeout_seconds: int = Field(default=60, ge=3, le=120)


class GoogleConfig(IntegrationConfig):
    """OAuth Google Calendar с выбором календаря после авторизации."""

    client_id: str = ""
    client_secret: SecretStr = SecretStr("")
    redirect_uri: str = ""
    calendar_id: str = "primary"


class YandexConfig(IntegrationConfig):
    """CalDAV Яндекса использует отдельный пароль приложения."""

    username: str = ""
    app_password: SecretStr = SecretStr("")
    calendar_id: str = ""


class LocalAIConfig(IntegrationConfig):
    """Флаг локального AI; физические модели и GPU в прикладной БД не сохраняются."""

    enabled: bool = True


SCHEMAS = {
    "smtp": SMTPConfig,
    "docling": DoclingConfig,
    "hh": HHConfig,
    "kontur": KonturConfig,
    "onec": OneCConfig,
    "google_calendar": GoogleConfig,
    "yandex_calendar": YandexConfig,
    "vlm": LocalAIConfig,
    "embedding": LocalAIConfig,
    "asr": LocalAIConfig,
}
TITLES = {
    "smtp": "SMTP и уведомления",
    "docling": "Docling",
    "hh": "HeadHunter",
    "kontur": "Контур.Фокус",
    "onec": "1С · справочники и кадровые события",
    "google_calendar": "Google Calendar",
    "yandex_calendar": "Яндекс Календарь",
    "vlm": "Shared VLM",
    "embedding": "Shared Embedding",
    "asr": "Локальная расшифровка",
}
SECRET_FIELDS = {"password", "api_key", "client_secret", "app_password"}
REQUIRED_FIELDS = {
    "smtp": ("host", "username", "password", "from_address"),
    "docling": ("api_key",),
    "hh": ("client_id", "client_secret", "redirect_uri"),
    "kontur": ("base_url", "api_key"),
    "onec": ("base_url", "username", "password"),
    "google_calendar": ("client_id", "client_secret", "redirect_uri"),
    "yandex_calendar": ("username", "app_password"),
    "vlm": (),
    "embedding": (),
    "asr": (),
}
FIELD_LABELS = {
    "enabled": "Включена",
    "host": "Сервер",
    "port": "Порт",
    "username": "Логин",
    "password": "Пароль",
    "from_address": "Адрес отправителя",
    "from_name": "Имя отправителя",
    "encryption": "Шифрование",
    "timeout_seconds": "Таймаут, сек.",
    "notifications_enabled": "Уведомления",
    "email_notifications_enabled": "Уведомления по почте",
    "test_mode": "Тестовый режим",
    "test_recipient": "Тестовый получатель",
    "api_key": "API-ключ",
    "client_id": "OAuth Client ID",
    "client_secret": "OAuth Client Secret",
    "redirect_uri": "OAuth callback URL",
    "employer_id": "ID работодателя",
    "user_agent": "User-Agent",
    "base_url": "URL кадровых событий",
    "directory_url": "URL полного снимка справочников",
    "directory_interval_hours": "Интервал обновления, часов (0 — вручную)",
    "calendar_id": "Календарь",
    "app_password": "Пароль приложения",
}
