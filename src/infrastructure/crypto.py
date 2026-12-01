# src/infrastructure/crypto.py
"""Аутентифицированное шифрование реквизитов; ключ остаётся вне PostgreSQL."""

from __future__ import annotations

import json

from cryptography.fernet import Fernet, InvalidToken

from domain.common import BusinessError


class FernetCipher:
    """Шифрует словарь секретов одним стабильным ключом окружения."""

    def __init__(self, key: str):
        """Проверяет формат ключа до доступа к прикладным данным."""
        try:
            self.fernet = Fernet(key.encode())
        except (ValueError, TypeError):
            raise BusinessError(
                "cipher_key", "Некорректный INTEGRATION_CREDENTIALS_KEY.", 503
            ) from None

    def encrypt(self, values: dict) -> str:
        """Возвращает ciphertext без исходных значений в repr."""
        return self.fernet.encrypt(json.dumps(values).encode()).decode()

    def decrypt(self, ciphertext: str) -> dict:
        """При несовпадении ключа останавливает операцию, не создавая новый ключ."""
        try:
            return json.loads(self.fernet.decrypt(ciphertext.encode()))
        except (InvalidToken, ValueError):
            raise BusinessError(
                "cipher_mismatch",
                "Ключ не соответствует сохранённым credentials. Восстановите исходный ключ.",
                503,
            ) from None
