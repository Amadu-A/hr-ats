# src/infrastructure/import_reader.py
"""Выбор ограниченного парсера корпоративного файла для application-порта импорта."""

from __future__ import annotations

from pathlib import Path

from domain.common import BusinessError
from infrastructure.imports import OrganizationPDFReader, read_workbook


class ImportReader:
    """Поддерживает только подтверждённые локальные PDF/XLSX, без загрузки URL."""

    def read(self, content: bytes, name: str) -> dict:
        """Выдаёт единый контракт строк и предупреждений о неоднозначности."""
        suffix = Path(name).suffix.lower()
        if suffix == ".pdf":
            return OrganizationPDFReader().read(content)
        if suffix == ".xlsx":
            return {"rows": read_workbook(content)}
        raise BusinessError("import_format", "Для импорта выберите PDF или XLSX.")
