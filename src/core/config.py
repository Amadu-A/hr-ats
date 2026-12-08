# src/core/config.py
"""Типизированные инфраструктурные настройки: baseline, приватный override, окружение процесса."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Скрывает секреты в диагностике и проверяет обязательную конфигурацию до старта."""

    model_config = SettingsConfigDict(
        env_file=(ROOT / ".env.example", ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )
    app_env: str = "development"
    django_secret_key: SecretStr = SecretStr("")
    django_debug: bool = False
    django_allowed_hosts: str = "localhost,127.0.0.1"
    django_csrf_trusted_origins: str = ""
    django_secure_cookies: bool = True
    django_ssl_redirect: bool = False
    default_timezone: str = "Europe/Moscow"
    database_engine: str = "postgresql"
    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_db: str = "hr_ats"
    postgres_user: str = "hr_ats"
    postgres_password: SecretStr = SecretStr("")
    rabbitmq_host: str = "rabbitmq"
    rabbitmq_port: int = 5672
    rabbitmq_user: str = "hr-ats"
    rabbitmq_vhost: str = "hr-ats"
    rabbitmq_password: SecretStr = SecretStr("")
    rabbitmq_container: str = ""
    rabbitmq_ownership_confirmed: bool = False
    shared_network: str = "ai-shared"
    web_bind_ip: str = "127.0.0.1"
    web_port: int = 8093
    hr_ats_image_tag: str = "local"
    media_root: str = "private-media"
    integration_credentials_key: SecretStr = SecretStr("")
    max_upload_bytes: int = Field(default=209715200, ge=1024, le=209715200)
    ai_timeout_seconds: int = Field(default=120, ge=10, le=300)
    ai_max_text_chars: int = Field(default=50000, ge=1000, le=100000)
    shared_vlm_base_url: str = "http://shared-vlm:8000/v1"
    shared_vlm_model: str = "shared-vlm"
    shared_embedding_base_url: str = "http://shared-embedding:8000/v1"
    shared_embedding_model: str = "shared-embedding"
    docling_base_url: str = "http://docling-eval:5001"
    docling_ocr_preset: str = "tesseract"
    docling_ocr_languages: str = "iso:ru,iso:en"
    asr_enabled: bool = True
    asr_model: str = "/models/current"
    asr_source_repository: str = ""
    asr_source_revision: str = ""
    asr_compute_type: str = "int8"
    asr_cpu_threads: int = Field(default=4, ge=1, le=8)
    asr_max_seconds: int = Field(default=7200, ge=60, le=14400)
    job_max_attempts: int = Field(default=3, ge=1, le=5)
    job_lease_seconds: int = Field(default=900, ge=60, le=14400)
    hh_poll_interval_seconds: int = Field(default=600, ge=300, le=900)
    integration_allowed_hosts: str = "smtp.mail.ru,api.hh.ru,hh.ru,oauth2.googleapis.com,accounts.google.com,www.googleapis.com,caldav.yandex.ru"
    onec_allowed_hosts: str = "192.168.10.30"
    onec_allowed_networks: str = "192.168.10.30/32"
    onec_allowed_ports: str = "80,443"
    onec_allow_http: bool = False
    backup_retention_days: int = Field(default=30, ge=1, le=30)
    candidate_retention_days: int = Field(default=0, ge=0)
    recording_retention_days: int = Field(default=0, ge=0)
    report_font_path: str = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    log_level: str = "INFO"

    @field_validator(
        "onec_allowed_hosts",
        "onec_allowed_ports",
        "onec_allowed_networks",
        "integration_allowed_hosts",
        mode="before",
    )
    @classmethod
    def normalize_allowlist(cls, value):
        """Принимает ранее сохранённый JSON-список и операторскую форму через запятую."""
        if isinstance(value, str) and value.strip().startswith("["):
            value = json.loads(value)
        parts = value if isinstance(value, list) else str(value).split(",")
        return ",".join(str(part).strip() for part in parts if str(part).strip())

    @model_validator(mode="after")
    def validate_deployment(self) -> Settings:
        """Запрещает production без PostgreSQL, ключей и отключённого DEBUG."""
        if self.app_env != "testing":
            if not self.django_secret_key.get_secret_value():
                raise ValueError("Требуется DJANGO_SECRET_KEY")
            if not self.integration_credentials_key.get_secret_value():
                raise ValueError("Требуется INTEGRATION_CREDENTIALS_KEY")
        if self.app_env == "production":
            if self.database_engine != "postgresql" or self.django_debug:
                raise ValueError("Production требует PostgreSQL и DEBUG=false")
            if not self.postgres_password.get_secret_value():
                raise ValueError("Требуется POSTGRES_PASSWORD")
        return self
