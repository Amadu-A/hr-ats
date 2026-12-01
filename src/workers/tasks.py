# src/workers/tasks.py
"""Тонкие Celery transport adapters; вся бизнес-логика выполняется application services."""

from __future__ import annotations

from core import container
from workers.celery_app import app


@app.task(name="hr-ats.execute")
def execute_job(job_id: str) -> None:
    """Передаёт только UUID задания, без документов и credentials в RabbitMQ."""
    container.job_service().execute(job_id)


@app.task(name="hr-ats.publish_outbox")
def publish_outbox() -> int:
    """Восстанавливает неопубликованные поручения после временного отказа брокера."""
    return container.outbox_publisher().pump()


@app.task(name="hr-ats.schedule")
def schedule_jobs() -> dict:
    """Создаёт напоминания и опросы с устойчивыми ключами дедупликации."""
    return container.job_service().schedule()
