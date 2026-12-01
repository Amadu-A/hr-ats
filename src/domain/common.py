# src/domain/common.py
"""Предметные ошибки и неизменяемый контекст прав; фреймворки здесь не используются."""

from __future__ import annotations

from dataclasses import dataclass, field


class BusinessError(Exception):
    """Передаёт безопасный код и русское описание ошибки транспортному слою."""

    def __init__(self, code: str, message: str, status: int = 400):
        """Сохраняет только сведения, допустимые для пользовательского ответа."""
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclass(frozen=True)
class Actor:
    """Идентификатор, явные разрешения и область данных текущего пользователя."""

    id: str
    permissions: frozenset[str] = field(default_factory=frozenset)
    admin: bool = False

    def allows(self, permission: str) -> bool:
        """Проверяет разрешение; отсутствие назначения означает отказ."""
        return self.admin or permission in self.permissions

    def require(self, permission: str) -> None:
        """Запрещает операцию без соответствующего разрешения."""
        if not self.allows(permission):
            raise BusinessError("forbidden", "Недостаточно прав для этой операции.", 403)
