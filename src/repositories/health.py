# src/repositories/health.py
"""Фактическая готовность БД и приватного хранилища без раскрытия конфигурации."""

from __future__ import annotations

import os
from pathlib import Path

from django.db import connection


def readiness_state(media_root: Path) -> dict:
    """Проверяет мигрированную таблицу и права volume; не запускает bootstrap."""
    result = {"database": False, "storage": False}
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM persistence_app_integration LIMIT 1")
            result["database"] = cursor.fetchone() is not None
        media_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        result["storage"] = os.access(media_root, os.W_OK)
    except Exception:
        pass
    return result
