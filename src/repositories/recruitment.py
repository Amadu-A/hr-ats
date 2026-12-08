# src/repositories/recruitment.py
"""ORM подбора: область видимости, блокировки и DTO без скрытых relation-запросов в UI."""

from __future__ import annotations

from django.db.models import Count, Q

from domain.common import Actor, BusinessError
from persistence_app import models as m
from repositories.common import assert_scope, candidate_scope, dto, get_record, vacancy_scope

VACANCY_FIELDS = "id title unit_id position_id customer_id customer_employee_id hr_id status employment_type headcount comment profile route route_version test_task it_template hh_vacancy_id created_at closed_at"
CANDIDATE_FIELDS = "id vacancy_id full_name email phone source status questionnaire ai_suggestions confirmed_fields stop_factors stop_explanation screening_required screening screening_confirmed screening_checked_by_id external_response_id shift_budget created_at"
RELATED = {
    "interview": (
        m.Interview,
        "id candidate_id interviewer_id kind starts_at ends_at status sequence answers scores question_snapshot external_ids created_at",
    ),
    "opinion": (m.Opinion, "id candidate_id author_id decision comment created_at updated_at"),
    "document": (
        m.Document,
        "id vacancy_id candidate_id kind original_name path size digest uploaded_by_id processing_basis extracted active template_attached created_at",
    ),
    "question": (
        m.Question,
        "id vacancy_id text expected_answer group order active confirmed source_document_id",
    ),
    "assignment": (m.Assignment, "id candidate_id snapshot status deadline evaluation"),
}


def vacancy_dto(record) -> dict:
    """Включает имена, уже загруженные select_related."""
    result = dto(record, VACANCY_FIELDS)
    result.update(
        unit_name=record.unit.name,
        hr_name=record.hr.get_full_name() or record.hr.username if record.hr else "Не назначен",
        customer_name=record.customer_employee.full_name
        if record.customer_employee
        else "Не указан",
        author_name=record.customer.get_full_name() or record.customer.username,
    )
    result["candidate_count"] = getattr(record, "candidate_count", 0)
    return result


class DjangoRecruitmentRepository:
    """Операции persistence одной предметной области подбора."""

    def pending_approvals(self, vacancy_id: str) -> bool:
        """Проверяет незавершённые согласования перед явным закрытием вакансии."""
        return m.Approval.objects.filter(
            candidate__vacancy_id=vacancy_id, status="pending"
        ).exists()

    def vacancies(self, actor: Actor, filters: dict) -> list[dict]:
        """Фильтрует доску на сервере и ограничивает объём ответа."""
        query = (
            vacancy_scope(actor)
            .select_related("unit", "hr", "customer", "customer_employee")
            .annotate(
                candidate_count=Count(
                    "candidates",
                    filter=Q(candidates__in=candidate_scope(actor))
                    if any(actor.allows(p) for p in ("recruit", "decide", "interview"))
                    else Q(candidates__id__isnull=True),
                    distinct=True,
                )
            )
        )
        if filters.get("q"):
            query = query.filter(
                Q(title__icontains=filters["q"][:150]) | Q(unit__name__icontains=filters["q"][:150])
            )
        if filters.get("mode") == "shift":
            query = query.filter(employment_type="shift")
        if filters.get("mode") == "action":
            query = query.filter(Q(status="new") | Q(hr_id=actor.id))
        for field in ("unit_id", "id"):
            if filters.get(field):
                query = query.filter(**{field: filters[field]})
        if filters.get("from"):
            query = query.filter(created_at__date__gte=filters["from"])
        if filters.get("to"):
            query = query.filter(created_at__date__lte=filters["to"])
        return [vacancy_dto(item) for item in query.order_by("-created_at")[:2000]]

    def vacancy(self, actor: Actor, pk: str, lock: bool = False) -> dict:
        """Проверяет область до блокировки; блокирует только основную строку PostgreSQL."""
        assert_scope(actor, pk)
        get_record(m.Vacancy, pk, lock=lock)
        record = m.Vacancy.objects.select_related(
            "unit", "hr", "customer", "customer_employee"
        ).get(pk=pk)
        return vacancy_dto(record)

    def save_vacancy(self, values: dict, pk: str | None = None) -> dict:
        """Записывает только проверенные поля use-case."""
        record = get_record(m.Vacancy, pk) if pk else m.Vacancy()
        for key, value in values.items():
            setattr(record, key, value)
        record.save()
        return vacancy_dto(record)

    def candidate(self, actor: Actor, pk: str, lock: bool = False) -> dict:
        """Отдельно ограничивает доступ к персональным данным кандидата."""
        if not any(actor.allows(key) for key in ("recruit", "interview", "decide", "onboard")):
            raise BusinessError("forbidden", "Нет доступа к анкетам кандидатов.", 403)
        record = get_record(m.Candidate, pk, lock=lock)
        assert_scope(actor, str(record.vacancy_id))
        if not candidate_scope(actor).filter(pk=record.id).exists():
            raise BusinessError("not_found", "Кандидат не найден или недоступен.", 404)
        if record.deleted_at:
            raise BusinessError("not_found", "Кандидат удалён.", 404)
        return dto(record, CANDIDATE_FIELDS)

    def candidates(self, actor: Actor, vacancy_id: str) -> list[dict]:
        """Использует ту же проверку доступа, что и детальная карточка."""
        assert_scope(actor, vacancy_id)
        if not any(actor.allows(key) for key in ("recruit", "interview", "decide")):
            return []
        return [
            dto(item, CANDIDATE_FIELDS)
            for item in candidate_scope(actor)
            .filter(vacancy_id=vacancy_id)
            .order_by("-created_at")[:1000]
        ]

    def save_candidate(self, values: dict, pk: str | None = None) -> dict:
        """Сохраняет явные поля анкеты и состояния."""
        record = get_record(m.Candidate, pk) if pk else m.Candidate()
        for key, value in values.items():
            setattr(record, key, value)
        record.save()
        return dto(record, CANDIDATE_FIELDS)

    def related(self, kind: str, candidate_id: str) -> list[dict]:
        """Читает записи только уже проверенного application-кандидата."""
        model, fields = RELATED[kind]
        return [
            dto(item, fields)
            for item in model.objects.filter(candidate_id=candidate_id).order_by("created_at")
        ]

    def save_related(self, kind: str, values: dict, pk: str | None = None) -> dict:
        """Сохраняет связанный объект, сохраняя уникальность на уровне БД."""
        model, fields = RELATED[kind]
        record = get_record(model, pk) if pk else model()
        for key, value in values.items():
            setattr(record, key, value)
        record.save()
        return dto(record, fields)

    def candidate_by_submission(self, vacancy_id, submission_id):
        """Ищет повтор подтверждения только в уже проверенной вакансии."""
        row = m.Candidate.objects.filter(
            vacancy_id=vacancy_id, submission_id=submission_id, deleted_at__isnull=True
        ).first()
        return dto(row, CANDIDATE_FIELDS) if row else None

    def private_document(self, pk, lock=False):
        """Читает и при изменении блокирует метаданные приватного оригинала."""
        return dto(get_record(m.Document, pk, lock=lock), RELATED["document"][1])

    def duplicate_document(self, vacancy_id, kind, digest, owner):
        """Ищет повтор загрузки среди доступных оригиналов той же вакансии."""
        query = m.Document.objects.filter(
            vacancy_id=vacancy_id,
            candidate_id=None,
            active=True,
            kind=kind,
            digest=digest,
            template_attached=True,
        )
        if kind == "resume":
            query = query.filter(uploaded_by_id=owner)
        row = query.first()
        return dto(row, RELATED["document"][1]) if row else None

    def expired_drafts(self, before):
        """Выбирает ограниченную порцию только непривязанных временных резюме."""
        return list(
            m.Document.objects.filter(
                kind="resume", active=True, candidate_id=None, created_at__lt=before
            ).values_list("pk", flat=True)[:100]
        )

    def questions(self, vacancy_id: str) -> list[dict]:
        """Сохраняет выключенные вопросы для истории и интерфейса редактирования."""
        return [
            dto(item, RELATED["question"][1])
            for item in m.Question.objects.filter(vacancy_id=vacancy_id).order_by(
                "order", "created_at"
            )
        ]

    def history(self, vacancy_id: str, actor: Actor) -> list[dict]:
        """Отбирает события по доступу к кандидатам до выдачи истории вакансии."""
        events = m.AuditEvent.objects.filter(vacancy_id=vacancy_id)
        if not actor.allows("view_all") or not any(
            actor.allows(p) for p in ("recruit", "decide", "interview")
        ):
            visible = (
                [
                    str(pk)
                    for pk in candidate_scope(actor)
                    .filter(vacancy_id=vacancy_id)
                    .values_list("id", flat=True)
                ]
                if any(actor.allows(p) for p in ("recruit", "decide", "interview"))
                else []
            )
            events = events.filter(Q(object_id=vacancy_id) | Q(object_id__in=visible))
        return [
            dict(
                dto(item, "id operation description changes created_at actor_id"),
                actor_name=item.actor.get_full_name() or item.actor.username
                if item.actor
                else "Система",
            )
            for item in events.select_related("actor").order_by("-created_at")[:500]
        ]

    def vacancy_documents(self, vacancy_id: str) -> list[dict]:
        """Материалы самой вакансии, не персональные документы других кандидатов."""
        return [
            dto(item, RELATED["document"][1])
            for item in m.Document.objects.filter(
                vacancy_id=vacancy_id, candidate__isnull=True, active=True, template_attached=True
            )
            .exclude(kind="resume")
            .order_by("created_at")
        ]
