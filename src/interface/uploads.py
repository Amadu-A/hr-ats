# src/interface/uploads.py
"""Раннее ограничение суммарной загрузки до записи полного файла во временное хранилище."""

from __future__ import annotations

from django.core.files.uploadhandler import FileUploadHandler, StopUpload

from core.config import Settings


class LimitedUploadHandler(FileUploadHandler):
    """Останавливает multipart stream после согласованного предела 200 МБ."""

    def __init__(self, request=None):
        """Читает только типизированный инфраструктурный лимит, не секретные значения."""
        super().__init__(request)
        self.limit, self.received = Settings().max_upload_bytes, 0

    def receive_data_chunk(self, raw_data, start):
        """Не позволяет обойти лимит несколькими файлами одного запроса."""
        self.received += len(raw_data)
        if self.received > self.limit:
            raise StopUpload(connection_reset=True)
        return raw_data

    def file_complete(self, file_size):
        """Оставляет создание UploadedFile штатным memory/temp handlers Django."""
        return None
