# src/core/timing.py
"""Единый декоратор времени операций без персональных данных и traceback-дублирования."""

from __future__ import annotations

import logging
from functools import wraps
from time import perf_counter


def timed(operation: str):
    """Измеряет значимую синхронную операцию монотонными часами."""

    def decorate(function):
        """Сохраняет сигнатуру и документацию оборачиваемого метода."""

        @wraps(function)
        def wrapped(*args, **kwargs):
            """Пишет единственную итоговую запись без содержимого команды."""
            started, status = perf_counter(), "error"
            try:
                result = function(*args, **kwargs)
                status = "success"
                return result
            finally:
                logging.getLogger(function.__module__).info(
                    "operation_timing operation=%s duration_ms=%.2f status=%s",
                    operation,
                    (perf_counter() - started) * 1000,
                    status,
                )

        return wrapped

    return decorate
