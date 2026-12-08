# src/core/container.py
"""Composition root ATS: единственное место сборки конкретных репозиториев, адаптеров и use cases."""

from __future__ import annotations

from datetime import UTC, datetime
from functools import cache
from pathlib import Path

from application.directory import DirectoryService
from application.integrations import IntegrationService
from application.jobs import JobService
from application.recruitment import RecruitmentService
from application.workflow import WorkflowService
from core.config import ROOT, Settings
from infrastructure.asr import LocalASR
from infrastructure.calendars import CalendarAdapter
from infrastructure.crypto import FernetCipher
from infrastructure.documents import DocumentProcessor
from infrastructure.email import SMTPAdapter
from infrastructure.hh import HHAdapter
from infrastructure.import_reader import ImportReader
from infrastructure.network import NetworkPolicy, SafeHTTP
from infrastructure.oauth import OAuthClient
from infrastructure.reports import ReportRenderer
from infrastructure.storage import LocalMediaStorage
from repositories.common import DjangoAudit, DjangoUnitOfWork
from repositories.directory import DjangoDirectoryRepository
from repositories.integrations import DjangoIntegrationRepository
from repositories.jobs import DjangoJobRepository
from repositories.processing import DjangoProcessingRepository
from repositories.recruitment import DjangoRecruitmentRepository
from repositories.workflow import DjangoWorkflowRepository


@cache
def configuration() -> Settings:
    """Кэширует только инфраструктуру, прикладные настройки всегда читаются заново из БД."""
    return Settings()


def clock() -> datetime:
    """Предоставляет единые UTC-часы application-операциям."""
    return datetime.now(UTC)


def storage() -> LocalMediaStorage:
    """Подключает один приватный project volume."""
    config = configuration()
    return LocalMediaStorage(ROOT / Path(config.media_root), config.max_upload_bytes)


def cipher() -> FernetCipher:
    """Создаёт шифрование со стабильным внешним ключом."""
    return FernetCipher(configuration().integration_credentials_key.get_secret_value())


def network_policy() -> NetworkPolicy:
    """Получает endpoint allowlist из операторской конфигурации."""
    return NetworkPolicy(configuration())


def http() -> SafeHTTP:
    """Ограничивает все внешние HTTP-ответы и исключает redirects."""
    return SafeHTTP(network_policy())


def directory_service() -> DirectoryService:
    """Собирает справочники, импорт и проверку назначенных исполнителей."""
    return DirectoryService(
        DjangoDirectoryRepository(), DjangoUnitOfWork(), DjangoAudit(), ImportReader()
    )


def organization_sync():
    """Собирает чтение полного снимка через тот же разрешённый HTTP-клиент."""
    from application.organization import OrganizationSync

    return OrganizationSync(directory_service(), integration_service(), http(), clock)


def integration_service() -> IntegrationService:
    """Внедряет отдельные crypto/network ports в управление прикладной конфигурацией."""
    return IntegrationService(
        DjangoIntegrationRepository(),
        cipher(),
        DjangoJobRepository(),
        DjangoUnitOfWork(),
        DjangoAudit(),
        network_policy(),
        OAuthClient(http()),
    )


def recruitment_service() -> RecruitmentService:
    """Собирает общий use-case подбора для HTML и REST API."""
    return RecruitmentService(
        DjangoRecruitmentRepository(),
        directory_service(),
        DjangoJobRepository(),
        DjangoUnitOfWork(),
        DjangoAudit(),
        storage(),
        ImportReader(),
    )


def workflow_service() -> WorkflowService:
    """Собирает атомарные маршруты согласований и кадровые переходы."""
    return WorkflowService(
        DjangoWorkflowRepository(),
        DjangoRecruitmentRepository(),
        directory_service(),
        DjangoJobRepository(),
        DjangoUnitOfWork(),
        DjangoAudit(),
        clock,
    )


def renderer() -> ReportRenderer:
    """Выбирает локальный кириллический шрифт отчётов из конфигурации."""
    return ReportRenderer(configuration().report_font_path)


def job_service() -> JobService:
    """Связывает durable задания с CPU/HTTP/SMTP адаптерами без ORM в Celery tasks."""
    integrations, policy, client = integration_service(), network_policy(), http()
    return JobService(
        DjangoJobRepository(),
        DjangoProcessingRepository(),
        DjangoRecruitmentRepository(),
        DjangoWorkflowRepository(),
        integrations,
        DjangoDirectoryRepository(),
        DocumentProcessor(client, configuration(), integrations, storage()),
        SMTPAdapter(policy),
        CalendarAdapter(client, policy, configuration().default_timezone),
        HHAdapter(client),
        LocalASR(configuration(), storage()),
        renderer(),
        storage(),
        OAuthClient(client),
        cipher(),
        DjangoUnitOfWork(),
        DjangoAudit(),
        configuration(),
        clock,
        organization_sync(),
    )


def notification_service():
    """Собирает подготовку отправок и защищённые действия над заданиями."""
    from application.notifications import NotificationService
    from infrastructure.calendars import interview_ics

    return NotificationService(
        DjangoJobRepository(),
        DjangoRecruitmentRepository(),
        DjangoWorkflowRepository(),
        DjangoProcessingRepository(),
        DjangoUnitOfWork(),
        DjangoAudit(),
        configuration(),
        interview_ics,
        storage(),
        DjangoDirectoryRepository(),
    )


def report_service():
    """Собирает аналитику и защищённый PDF карточки согласования."""
    from application.reporting import ReportingService
    from repositories.reporting import DjangoReportingRepository

    return ReportingService(
        DjangoReportingRepository(),
        recruitment_service(),
        workflow_service(),
        renderer(),
        DjangoProcessingRepository(),
        DjangoWorkflowRepository(),
    )


def outbox_publisher():
    """Публикует только UUID в собственные очереди shared RabbitMQ."""
    from infrastructure.outbox import OutboxPublisher
    from workers.celery_app import app

    return OutboxPublisher(DjangoJobRepository(), app)


def readiness() -> dict:
    """Проверяет БД и storage web; опциональный AI не блокирует ручную работу."""
    from repositories.health import readiness_state

    return readiness_state(storage().root)


def command_router():
    """Внедряет factories в общий HTML/REST transport router."""
    from interface.commands import CommandRouter

    return CommandRouter(
        recruitment_service,
        workflow_service,
        directory_service,
        integration_service,
        notification_service,
    )


def reader_router():
    """Внедряет application readers без создания adapters в CBV."""
    from interface.readers import ReaderRouter

    return ReaderRouter(
        recruitment_service,
        workflow_service,
        directory_service,
        integration_service,
        notification_service,
        report_service,
    )


def profile_template() -> bytes:
    """Подключает шаблон профиля вакансии для кадровых заказчиков."""
    from infrastructure.imports import profile_template as build_profile

    return build_profile()


def directory_template() -> bytes:
    """Подключает синтетический Excel renderer к контроллеру скачивания."""
    from infrastructure.imports import workbook_template

    return workbook_template()
