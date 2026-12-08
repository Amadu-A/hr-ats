# src/repositories/integrations.py
"""Хранилище настроек и ciphertext; transport никогда не обращается к этим моделям напрямую."""

from __future__ import annotations

from django.utils import timezone

from domain.common import BusinessError
from persistence_app.models import Integration
from repositories.common import dto


class DjangoIntegrationRepository:
    """Чтение свежих настроек на каждую операцию без process-cache прикладной конфигурации."""

    def get(self, slug: str, lock: bool = False) -> dict:
        """Возвращает доверенному application-слою зашифрованную запись."""
        query = Integration.objects.select_for_update() if lock else Integration.objects
        row = query.filter(slug=slug).first()
        if not row:
            raise BusinessError(
                "integration_missing", "Настройки интеграции ещё не инициализированы.", 409
            )
        return dto(
            row, "id slug config ciphertext status last_checked_at error_code directory_state"
        )

    def initialize(self, slug: str, config: dict, ciphertext: str) -> bool:
        """Создаёт только отсутствующую запись, включая намеренно очищенную ранее конфигурацию."""
        _, created = Integration.objects.get_or_create(
            slug=slug, defaults={"config": config, "ciphertext": ciphertext}
        )
        return created

    def save(self, slug: str, config: dict, ciphertext: str, status: str = "unverified") -> None:
        """Сохраняет прикладную конфигурацию без изменения инфраструктуры."""
        Integration.objects.filter(slug=slug).update(
            config=config,
            ciphertext=ciphertext,
            status=status,
            error_code="",
            updated_at=timezone.now(),
        )

    def directory_synced(self, state: dict) -> None:
        """Сохраняет время последней успешной синхронизации отдельно от кадровых событий."""
        Integration.objects.filter(slug="onec").update(directory_state=state)

    def checked(self, slug: str, status: str, error_code: str = "") -> None:
        """Фиксирует только фактическую проверку сетевого адаптера."""
        Integration.objects.filter(slug=slug).update(
            status=status, error_code=error_code, last_checked_at=timezone.now()
        )
