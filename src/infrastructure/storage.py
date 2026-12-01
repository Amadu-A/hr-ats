# src/infrastructure/storage.py
"""Приватное файловое хранилище с лимитами, сигнатурами форматов и защитой путей."""

from __future__ import annotations

import hashlib
import os
import zipfile
from pathlib import Path
from uuid import uuid4

from domain.common import BusinessError


class LocalMediaStorage:
    """Работает только внутри project volume, не публикует файловых URL."""

    def __init__(self, root: Path, limit: int):
        """Задаёт закрытый корень и согласованный предел размера."""
        self.root, self.limit = root.resolve(), limit

    def _path(self, name: str) -> Path:
        """Не допускает traversal и переход по symlink за пределы private volume."""
        path = (self.root / name).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise BusinessError("storage_path", "Некорректный путь файла.")
        return path

    def save(self, stream, name: str, allowed: set[str]) -> dict:
        """Проверяет расширение, фактическую сигнатуру и размер до атомарного сохранения."""
        suffix = Path(name).suffix.lower()
        if suffix not in allowed:
            raise BusinessError("file_type", "Недопустимый формат файла.")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        relative = str(uuid4()) + suffix
        path, digest, size = self._path(relative), hashlib.sha256(), 0
        try:
            with path.open("xb") as output:
                os.chmod(path, 0o600)
                while chunk := stream.read(1024 * 1024):
                    size += len(chunk)
                    if size > self.limit:
                        raise BusinessError(
                            "file_size", "Превышен допустимый размер файла (200 МБ)."
                        )
                    digest.update(chunk)
                    output.write(chunk)
            if not size:
                raise BusinessError("file_empty", "Нельзя загрузить пустой файл.")
            with path.open("rb") as content:
                header = content.read(16)
            if suffix == ".pdf" and not header.startswith(b"%PDF-"):
                raise BusinessError("file_signature", "Файл не является PDF.")
            if suffix in (".docx", ".xlsx"):
                with zipfile.ZipFile(path) as archive:
                    members = archive.infolist()
                    if sum(item.file_size for item in members) > self.limit * 3 or any(
                        item.file_size > self.limit for item in members
                    ):
                        raise BusinessError(
                            "archive_size", "Слишком большой распакованный документ."
                        )
                    required = "word/document.xml" if suffix == ".docx" else "xl/workbook.xml"
                    if required not in archive.namelist():
                        raise BusinessError(
                            "file_signature", "Содержимое не соответствует формату документа."
                        )
            signatures = {
                ".wav": header.startswith(b"RIFF"),
                ".mp3": header.startswith(b"ID3") or header[:1] == b"\xff",
                ".mp4": header[4:8] == b"ftyp",
                ".m4a": header[4:8] == b"ftyp",
                ".ogg": header.startswith(b"OggS"),
                ".webm": header.startswith(b"\x1aE\xdf\xa3"),
            }
            if suffix in signatures and not signatures[suffix]:
                raise BusinessError(
                    "file_signature", "Содержимое не соответствует формату аудио/видео."
                )
        except zipfile.BadZipFile:
            path.unlink(missing_ok=True)
            raise BusinessError("file_signature", "Повреждённый документ DOCX/XLSX.") from None
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return {
            "path": relative,
            "original_name": Path(name.replace("\\", "/")).name[:250],
            "size": size,
            "digest": digest.hexdigest(),
        }

    def open(self, path: str):
        """Открывает один проверенный внутренний путь."""
        try:
            return self._path(path).open("rb")
        except FileNotFoundError:
            raise BusinessError("file_missing", "Оригинал файла недоступен.", 404) from None

    def delete(self, path: str) -> None:
        """Удаляет только один файл текущего private volume."""
        self._path(path).unlink(missing_ok=True)
