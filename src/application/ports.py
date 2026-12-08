# src/application/ports.py
"""Контракты атомарности, аудита и приватных файлов для application use cases."""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import BinaryIO, Protocol


class UnitOfWork(Protocol):
    """Определяет границу одной атомарной бизнес-операции."""

    def transaction(self) -> AbstractContextManager:
        """Возвращает контекст с откатом при исключении."""
        ...


class Audit(Protocol):
    """Записывает предметное событие в текущей транзакции."""

    def record(
        self,
        actor_id: str | None,
        operation: str,
        object_id: str,
        vacancy_id: str | None = None,
        description: str = "",
        changes: dict | None = None,
    ) -> None:
        """Сохраняет только разрешённое описание, без credentials."""
        ...


class MediaStorage(Protocol):
    """Изолирует приложение от физических путей private volume."""

    def save(self, stream: BinaryIO, name: str, allowed: set[str]) -> dict:
        """Валидирует размер/тип и возвращает метаданные сохранённого файла."""
        ...

    def open(self, path: str) -> BinaryIO:
        """Открывает файл после application permission check."""
        ...

    def delete(self, path: str) -> None:
        """Идемпотентно удаляет один принадлежащий проекту файл."""
        ...
