# src/interface/errors.py
"""Предметные ошибки переводятся в стабильный безопасный HTTP JSON-контракт."""

from __future__ import annotations

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from domain.common import BusinessError


def exception_handler(error, context):
    """Исключает значения credentials из ответа и различает конфликты конкурентной записи."""
    if isinstance(error, BusinessError):
        return Response(
            {"error": {"code": error.code, "message": error.message}}, status=error.status
        )
    if isinstance(error, IntegrityError):
        return Response(
            {
                "error": {
                    "code": "conflict",
                    "message": "Конкурирующее изменение или дубликат записи. Обновите страницу.",
                }
            },
            status=409,
        )
    if isinstance(error, (KeyError, ValueError, TypeError, DjangoValidationError)):
        return Response(
            {
                "error": {
                    "code": "invalid_input",
                    "message": "Проверьте обязательные поля, типы и форматы значений.",
                }
            },
            status=400,
        )
    return drf_exception_handler(error, context)
