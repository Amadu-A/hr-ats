# src/persistence_app/management/commands/bootstrap.py
"""Идемпотентное первоначальное заполнение ролей и настроек, без демонстрационных кандидатов."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from core import container
from core.seed import seed_integrations
from repositories.directory import bootstrap_roles
from repositories.integrations import DjangoIntegrationRepository


class Command(BaseCommand):
    """Запускается up.sh после миграций и не сбрасывает пользователей или настройки БД."""

    help = "Создать отсутствующие роли и импортировать настройки интеграций один раз"

    def handle(self, *args, **options):
        """Показывает только число созданных конфигураций без их содержимого."""
        bootstrap_roles()
        count = seed_integrations(DjangoIntegrationRepository(), container.cipher())
        self.stdout.write(f"Создано конфигураций интеграций: {count}")
