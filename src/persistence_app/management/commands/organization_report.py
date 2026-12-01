# src/persistence_app/management/commands/organization_report.py
"""SQL-счётчики организационной структуры без вывода персональных данных."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from repositories.directory import DjangoDirectoryRepository


class Command(BaseCommand):
    """Даёт реальные количества, число дубликатов и распределение по глубине."""

    help = "Проверить фактические counts организационной структуры"

    def handle(self, *args, **options):
        """Выводит агрегаты, пригодные для операторского отчёта."""
        self.stdout.write(
            json.dumps(DjangoDirectoryRepository().counts(), ensure_ascii=False, indent=2)
        )
