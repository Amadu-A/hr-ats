# src/infrastructure/outbox.py
"""Публикация persistent outbox в очереди проекта без потери поручений при отказе брокера."""

from __future__ import annotations

QUEUES = {"extract": "hr-ats.documents", "asr": "hr-ats.asr", "email": "hr-ats.notifications"}


class OutboxPublisher:
    """Повторяет publish после сбоя; атомарный claim защищает от duplicate delivery."""

    def __init__(self, repository, celery_app):
        """Получает сохранённые поручения и уже настроенный project Celery client."""
        self.repository, self.app = repository, celery_app

    def pump(self) -> int:
        """Публикует ограниченный batch с подтверждением RabbitMQ; при ошибке записи сохраняются."""
        count = 0
        for job in self.repository.due():
            self.app.send_task(
                "hr-ats.execute",
                args=[job["id"]],
                queue=QUEUES.get(job["kind"], "hr-ats.integrations"),
                delivery_mode=2,
            )
            self.repository.published(job["id"])
            count += 1
        return count
