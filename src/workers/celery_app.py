# src/workers/celery_app.py
"""Celery использует только отдельный vhost hr-ats; результаты и lease находятся в PostgreSQL."""

from __future__ import annotations

import os
from urllib.parse import quote

from celery import Celery
from kombu import Queue

from core.config import Settings

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
config = Settings()
user, password, vhost = (
    quote(value, safe="")
    for value in (
        config.rabbitmq_user,
        config.rabbitmq_password.get_secret_value(),
        config.rabbitmq_vhost,
    )
)
app = Celery(
    "hr-ats",
    broker=f"amqp://{user}:{password}@{config.rabbitmq_host}:{config.rabbitmq_port}/{vhost}",
    include=["workers.tasks"],
)
app.conf.update(
    task_default_queue="hr-ats.integrations",
    task_default_exchange="hr-ats",
    task_default_routing_key="hr-ats.integrations",
    task_queues=[
        Queue(name, routing_key=name)
        for name in (
            "hr-ats.documents",
            "hr-ats.asr",
            "hr-ats.notifications",
            "hr-ats.integrations",
        )
    ],
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    worker_enable_remote_control=True,
    worker_hijack_root_logger=False,
    broker_connection_retry_on_startup=True,
    broker_connection_max_retries=5,
    broker_connection_timeout=5,
    broker_transport_options={"confirm_publish": True},
    task_publish_retry_policy={
        "max_retries": 3,
        "interval_start": 0,
        "interval_step": 1,
        "interval_max": 3,
    },
    task_soft_time_limit=600,
    task_time_limit=660,
    beat_schedule={
        "outbox": {"task": "hr-ats.publish_outbox", "schedule": 5.0},
        "reminders": {"task": "hr-ats.schedule", "schedule": 60.0},
    },
)
