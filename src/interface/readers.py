# src/interface/readers.py
"""Единый транспортный выбор авторизованных application readers для HTML и REST."""

from __future__ import annotations

from domain.common import BusinessError


class ReaderRouter:
    """Получает фабрики use cases; список доступных ресурсов фиксирован."""

    def __init__(
        self,
        recruitment_factory,
        workflow_factory,
        directory_factory,
        integration_factory,
        notification_factory,
        report_factory,
    ):
        """Не создаёт сетевые или ORM adapters внутри transport."""
        self.recruitment_factory, self.workflow_factory, self.directory_factory = (
            recruitment_factory,
            workflow_factory,
            directory_factory,
        )
        self.integration_factory, self.notification_factory, self.report_factory = (
            integration_factory,
            notification_factory,
            report_factory,
        )

    def read(self, actor, resource: str, pk: str | None, filters: dict):
        """Направляет запрос к одной явной операции чтения."""
        if resource == "vacancies":
            service = self.recruitment_factory()
            return service.vacancy(actor, str(pk)) if pk else service.board(actor, filters)
        if resource == "candidates":
            return self.recruitment_factory().candidate(actor, str(pk))
        if resource == "processes":
            return self.workflow_factory().candidate_processes(actor, str(pk))
        if resource == "tasks":
            return self.workflow_factory().tasks(actor)
        if resource == "hires":
            return self.workflow_factory().hires(actor)
        if resource == "reserve":
            return self.workflow_factory().reserve(actor)
        if resource == "directories":
            return self.directory_factory().list(actor, str(pk))
        if resource == "integrations":
            return self.integration_factory().list(actor)
        if resource == "jobs":
            return self.notification_factory().job(actor, str(pk))
        if resource == "analytics":
            return self.report_factory().statistics(actor, filters)
        if resource == "choices":
            return self.directory_factory().choices(actor)
        raise BusinessError("resource_not_found", "Ресурс не найден.", 404)
