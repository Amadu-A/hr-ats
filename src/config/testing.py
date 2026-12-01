# src/config/testing.py
"""Изолированная конфигурация тестов без использования секретов и интеграций владельца."""

from __future__ import annotations

import os

os.environ["APP_ENV"] = "testing"
os.environ.setdefault("DATABASE_ENGINE", "sqlite")
os.environ["DJANGO_SECRET_KEY"] = "synthetic-isolated-testing-key-only"
os.environ["INTEGRATION_CREDENTIALS_KEY"] = "c3ludGhldGljLXRlc3RzLWtleS0wMDAwMDAwMDAwMDA="

from config import settings as base  # noqa: E402

globals().update({name: getattr(base, name) for name in dir(base) if name.isupper()})
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
MEDIA_ROOT = base.ROOT / ".tmp/test-media"
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
LOGGING = {"version": 1, "disable_existing_loggers": True}
MIDDLEWARE = [entry for entry in base.MIDDLEWARE if "WhiteNoiseMiddleware" not in entry]
