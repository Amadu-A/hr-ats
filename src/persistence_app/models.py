# src/persistence_app/models.py
"""Согласованная схема ATS: справочники, подбор, версии согласований, выход и надёжные задания."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class Record(models.Model):
    """Общие UUID и временные отметки; самостоятельной таблицы нет."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Служебная абстрактная основа."""

        abstract = True


class Unit(Record):
    """Подразделение с явным внешним ключом импорта и иерархией."""

    name = models.CharField(max_length=250)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT)
    external_key = models.CharField(max_length=250, unique=True)
    manager = models.ForeignKey(
        "Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="managed_units"
    )
    active = models.BooleanField(default=True)
    import_hash = models.CharField(max_length=64, blank=True)

    def __str__(self) -> str:
        """Показывает название в административных формах."""
        return self.name


class Position(Record):
    """Должность и редактируемые шаблоны; вакансия получает собственный снимок."""

    unit = models.ForeignKey(Unit, null=True, blank=True, on_delete=models.PROTECT)
    name = models.CharField(max_length=250)
    external_key = models.CharField(max_length=250, unique=True)
    profile = models.JSONField(default=dict, blank=True)
    route = models.JSONField(default=list, blank=True)
    employment_type = models.CharField(max_length=16, default="office")
    route_version = models.PositiveIntegerField(default=1)
    embedding = models.JSONField(default=list, blank=True)
    active = models.BooleanField(default=True)
    import_hash = models.CharField(max_length=64, blank=True)

    def __str__(self) -> str:
        """Обозначает должность для выбора пользователем."""
        return self.name


class Employee(Record):
    """Сотрудник справочника; импорт не создаёт активную учётную запись."""

    external_key = models.CharField(max_length=250, unique=True)
    full_name = models.CharField(max_length=250)
    full_name_genitive = models.CharField(max_length=250, blank=True)
    internal_phone = models.CharField(max_length=80, blank=True)
    unit = models.ForeignKey(Unit, null=True, blank=True, on_delete=models.PROTECT)
    position = models.ForeignKey(Position, null=True, blank=True, on_delete=models.PROTECT)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=80, blank=True)
    active = models.BooleanField(default=True)
    import_hash = models.CharField(max_length=64, blank=True)

    def __str__(self) -> str:
        """Показывает ФИО в формах без дополнительных персональных данных."""
        return self.full_name


class DirectoryEntry(Record):
    """Версионируемые элементы справочников: офисы, вопросы, навыки, ставки и шаблоны."""

    kind = models.CharField(max_length=40)
    external_key = models.CharField(max_length=250, null=True, blank=True, unique=True)
    name = models.CharField(max_length=250)
    data = models.JSONField(default=dict)
    version = models.PositiveIntegerField(default=1)
    active = models.BooleanField(default=True)

    class Meta:
        """Не допускает совпадающие ключи в одном справочнике."""

        constraints = [models.UniqueConstraint(fields=["kind", "name"], name="directory_kind_name")]

    def __str__(self) -> str:
        """Название элемента для администратора."""
        return self.name


class Vacancy(Record):
    """Заявка с фиксированным профилем, маршрутом и ответственным HR."""

    title = models.CharField(max_length=250)
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT)
    position = models.ForeignKey(Position, null=True, on_delete=models.PROTECT)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="requested_vacancies"
    )
    customer_employee = models.ForeignKey(Employee, null=True, on_delete=models.PROTECT)
    hr = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.PROTECT,
        related_name="recruited_vacancies",
    )
    status = models.CharField(max_length=20, default="new", db_index=True)
    employment_type = models.CharField(max_length=16, default="office")
    headcount = models.PositiveSmallIntegerField(default=1)
    comment = models.TextField(blank=True)
    profile = models.JSONField(default=dict)
    route = models.JSONField(default=list)
    route_version = models.PositiveIntegerField(default=1)
    test_task = models.JSONField(default=dict, blank=True)
    it_template = models.JSONField(default=dict, blank=True)
    hh_vacancy_id = models.CharField(max_length=80, blank=True)
    closed_at = models.DateTimeField(null=True)

    class Meta:
        """Количество сотрудников положительно также при прямой записи в БД."""

        constraints = [
            models.CheckConstraint(condition=Q(headcount__gte=1), name="vacancy_headcount_positive")
        ]


class Candidate(Record):
    """Кандидат конкретной вакансии с исходными и проверенными значениями анкеты."""

    vacancy = models.ForeignKey(Vacancy, on_delete=models.PROTECT, related_name="candidates")
    full_name = models.CharField(max_length=250)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=20, default="response", db_index=True)
    source = models.CharField(max_length=80, blank=True)
    submission_id = models.UUIDField(null=True, unique=True, editable=False)
    questionnaire = models.JSONField(default=dict)
    ai_suggestions = models.JSONField(default=dict)
    confirmed_fields = models.JSONField(default=list)
    stop_factors = models.JSONField(default=list)
    stop_explanation = models.TextField(blank=True)
    screening_required = models.BooleanField(default=False)
    screening = models.JSONField(default=dict)
    screening_confirmed = models.BooleanField(default=False)
    shift_budget = models.JSONField(default=dict)
    screening_checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT
    )
    external_response_id = models.CharField(max_length=160, null=True, unique=True)
    deleted_at = models.DateTimeField(null=True)


class Document(Record):
    """Метаданные приватного файла; URL всегда проходит проверку предметных прав."""

    vacancy = models.ForeignKey(Vacancy, on_delete=models.PROTECT)
    candidate = models.ForeignKey(
        Candidate, null=True, on_delete=models.PROTECT, related_name="documents"
    )
    kind = models.CharField(max_length=32)
    original_name = models.CharField(max_length=250)
    path = models.CharField(max_length=300)
    size = models.PositiveBigIntegerField()
    digest = models.CharField(max_length=64)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    template_attached = models.BooleanField(default=True)
    processing_basis = models.CharField(max_length=500, blank=True)
    extracted = models.JSONField(default=dict)
    active = models.BooleanField(default=True)


class Question(Record):
    """Вопрос вакансии, порядок и происхождение; удаление заменено выключением."""

    vacancy = models.ForeignKey(Vacancy, on_delete=models.CASCADE, related_name="questions")
    text = models.TextField()
    expected_answer = models.TextField(blank=True)
    group = models.CharField(max_length=20, default="hard_general")
    order = models.PositiveSmallIntegerField(default=0)
    active = models.BooleanField(default=True)
    confirmed = models.BooleanField(default=True)
    source_document = models.ForeignKey(Document, null=True, on_delete=models.SET_NULL)


class Interview(Record):
    """Одна встреча с независимыми ответами, оценками и внешними событиями календарей."""

    candidate = models.ForeignKey(Candidate, on_delete=models.PROTECT, related_name="interviews")
    interviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=16, default="hr")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    status = models.CharField(max_length=16, default="scheduled")
    sequence = models.PositiveIntegerField(default=0)
    answers = models.JSONField(default=dict)
    scores = models.JSONField(default=dict)
    question_snapshot = models.JSONField(default=list)
    external_ids = models.JSONField(default=dict)


class Opinion(Record):
    """Мнение автора по кандидату с обязательным комментарием."""

    candidate = models.ForeignKey(Candidate, on_delete=models.PROTECT, related_name="opinions")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    decision = models.CharField(max_length=20)
    comment = models.TextField()

    class Meta:
        """Один актуальный голос автора; прежние изменения отражены аудитом."""

        constraints = [
            models.UniqueConstraint(
                fields=["candidate", "author"], name="opinion_candidate_author"
            ),
            models.CheckConstraint(condition=~Q(comment=""), name="opinion_comment_required"),
        ]


class Approval(Record):
    """Неизменяемый снимок версии маршрута для отдельного предметного решения."""

    candidate = models.ForeignKey(Candidate, on_delete=models.PROTECT, related_name="approvals")
    kind = models.CharField(max_length=20)
    status = models.CharField(max_length=20, default="pending")
    route_snapshot = models.JSONField()
    payload_snapshot = models.JSONField(default=dict)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        """Два активных согласования одного типа запрещены базой."""

        constraints = [
            models.UniqueConstraint(
                fields=["candidate", "kind"],
                condition=Q(status="pending"),
                name="one_pending_approval",
            )
        ]


class ApprovalStep(Record):
    """Последовательное назначение с отзывом только до начала следующего шага."""

    approval = models.ForeignKey(Approval, on_delete=models.PROTECT, related_name="steps")
    order = models.PositiveSmallIntegerField()
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    title = models.CharField(max_length=250)
    role = models.CharField(max_length=32)
    required = models.BooleanField(default=True)
    status = models.CharField(max_length=20, default="waiting")
    comment = models.TextField(blank=True)
    decided_at = models.DateTimeField(null=True)
    started_at = models.DateTimeField(null=True)

    class Meta:
        """Упорядочивает шаги и исключает одинаковые номера."""

        ordering = ["order"]
        constraints = [
            models.UniqueConstraint(fields=["approval", "order"], name="approval_step_order")
        ]


class Assignment(Record):
    """Тестовое задание кандидату создаётся однократно после первого интервью."""

    candidate = models.OneToOneField(Candidate, on_delete=models.PROTECT)
    snapshot = models.JSONField()
    status = models.CharField(max_length=20, default="ready")
    deadline = models.DateTimeField(null=True)
    evaluation = models.JSONField(default=dict)


class Offer(Record):
    """Оффер с зафиксированными условиями и фактом ручного подписания HR."""

    candidate = models.OneToOneField(Candidate, on_delete=models.PROTECT, related_name="offer")
    status = models.CharField(max_length=20, default="draft")
    data = models.JSONField(default=dict)
    signed_at = models.DateTimeField(null=True)
    signed_document = models.ForeignKey(Document, null=True, on_delete=models.PROTECT)


class NewHire(Record):
    """Карточка выхода, стажировки и трёх календарных месяцев испытательного срока."""

    candidate = models.OneToOneField(Candidate, on_delete=models.PROTECT)
    start_date = models.DateField()
    probation_end = models.DateField()
    internship_end = models.DateField(null=True)
    manager = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="managed_hires"
    )
    mentor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="mentored_hires"
    )
    status = models.CharField(max_length=20, default="preboarding")
    tasks = models.TextField(blank=True)
    final_comment = models.TextField(blank=True)
    frd = models.JSONField(default=dict, blank=True)


class ITRequest(Record):
    """Отдельная IT-заявка выхода; выполнение связано с пунктом чек-листа."""

    hire = models.OneToOneField(NewHire, on_delete=models.PROTECT)
    status = models.CharField(max_length=20, default="draft")
    data = models.JSONField(default=dict)
    completed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)


class ChecklistItem(Record):
    """Поручение онбординга с дедлайном и автором завершения."""

    hire = models.ForeignKey(NewHire, on_delete=models.PROTECT, related_name="checklist")
    key = models.CharField(max_length=100)
    title = models.CharField(max_length=250)
    phase = models.CharField(max_length=20)
    deadline = models.DateField()
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.PROTECT,
        related_name="checklist_tasks",
    )
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.PROTECT,
        related_name="completed_items",
    )
    completed_at = models.DateTimeField(null=True)

    class Meta:
        """Повторный bootstrap не создаёт одинаковые пункты."""

        constraints = [models.UniqueConstraint(fields=["hire", "key"], name="hire_checklist_key")]


class ReserveEntry(Record):
    """Рекомендация в резерв сохраняет источник и историю перемещений."""

    candidate = models.OneToOneField(Candidate, on_delete=models.PROTECT)
    original_vacancy = models.ForeignKey(Vacancy, on_delete=models.PROTECT)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    comment = models.TextField()
    active = models.BooleanField(default=True)


class Integration(Record):
    """Типизированная конфигурация и отдельный ciphertext; bootstrap выполняется только один раз."""

    directory_state = models.JSONField(default=dict, blank=True)
    slug = models.CharField(max_length=40, unique=True)
    config = models.JSONField(default=dict)
    ciphertext = models.TextField(blank=True)
    status = models.CharField(max_length=40, default="unverified")
    last_checked_at = models.DateTimeField(null=True)
    error_code = models.CharField(max_length=100, blank=True)


class Job(Record):
    """Durable outbox и lease выполнения; брокер переносит только UUID задания."""

    key = models.CharField(max_length=250, unique=True)
    kind = models.CharField(max_length=40, db_index=True)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=24, default="queued", db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    available_at = models.DateTimeField()
    lease_until = models.DateTimeField(null=True)
    published_at = models.DateTimeField(null=True)
    error_code = models.CharField(max_length=100, blank=True)
    result = models.JSONField(default=dict)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)


class Delivery(Record):
    """Приём SMTP подтверждается отдельно; неопределённый исход не повторяется автоматически."""

    key = models.CharField(max_length=250, unique=True)
    candidate = models.ForeignKey(Candidate, null=True, on_delete=models.PROTECT)
    recipient = models.EmailField()
    subject = models.CharField(max_length=250)
    body = models.TextField()
    document_ids = models.JSONField(default=list)
    status = models.CharField(max_length=20, default="queued")
    attempts = models.PositiveSmallIntegerField(default=0)
    sent_at = models.DateTimeField(null=True)
    error_code = models.CharField(max_length=100, blank=True)


class PersonnelEvent(Record):
    """Кадровое событие 1С сохраняется до подтверждения кадрового HTTP-контракта."""

    hire = models.ForeignKey(NewHire, on_delete=models.PROTECT)
    key = models.CharField(max_length=250, unique=True)
    kind = models.CharField(max_length=40)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=20, default="blocked")
    error_code = models.CharField(max_length=100, default="personnel_contract_missing")


class AuditEvent(Record):
    """Неизменяемая история операций без значений секретов и технических логов анкет."""

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    vacancy = models.ForeignKey(Vacancy, null=True, on_delete=models.PROTECT)
    object_id = models.CharField(max_length=100, blank=True)
    changes = models.JSONField(default=dict, blank=True)
    operation = models.CharField(max_length=100)
    description = models.CharField(max_length=500, blank=True)
