# src/repositories/workflow.py
"""ORM согласований, офферов, кадрового резерва и онбординга с блокировками строк."""

from __future__ import annotations

import hashlib

from django.db.models import Q
from django.utils import timezone

from domain.common import Actor
from persistence_app import models as m
from repositories.common import dto, get_record, vacancy_scope

APPROVAL_FIELDS = "id candidate_id kind status route_snapshot payload_snapshot version created_at"
STEP_FIELDS = (
    "id approval_id order assignee_id title role required status comment decided_at started_at"
)
OFFER_FIELDS = "id candidate_id status data signed_at signed_document_id created_at"
HIRE_FIELDS = "id candidate_id start_date probation_end internship_end manager_id mentor_id status tasks final_comment frd"
CHECK_FIELDS = "id hire_id key title phase deadline assignee_id completed_by_id completed_at"
RESERVE_FIELDS = "id candidate_id original_vacancy_id author_id comment active created_at"


class DjangoWorkflowRepository:
    """Сохраняет только проверенные application-переходы; модели не содержат бизнес-процесс."""

    def approvals(self, candidate_id: str) -> list[dict]:
        """Читает версии процессов и фиксированный порядок шагов."""
        return [
            self.approval(str(row.id))
            for row in m.Approval.objects.filter(candidate_id=candidate_id).order_by("created_at")
        ]

    def approval(self, pk: str, lock: bool = False) -> dict:
        """Блокирует родительский процесс для всех операций шага."""
        row = get_record(m.Approval, pk, lock=lock)
        return {
            **dto(row, APPROVAL_FIELDS),
            "steps": [dto(step, STEP_FIELDS) for step in row.steps.order_by("order")],
        }

    def create_approval(
        self, candidate_id: str, kind: str, route: list[dict], payload: dict
    ) -> dict:
        """Фиксирует снимок и создаёт шаги; вызывается внутри application transaction."""
        row = m.Approval.objects.create(
            candidate_id=candidate_id,
            kind=kind,
            route_snapshot=route,
            payload_snapshot=payload,
            version=m.Approval.objects.filter(candidate_id=candidate_id, kind=kind).count() + 1,
        )
        for index, step in enumerate(route):
            m.ApprovalStep.objects.create(
                approval=row,
                order=index,
                assignee_id=step["assignee_id"],
                title=step["title"],
                role=step.get("role", "manager"),
                required=step.get("required", True),
                status="ready" if index == 0 else "waiting",
            )
        return self.approval(str(row.id))

    def update_approval(self, pk: str, status: str) -> None:
        """Изменяет состояние процесса, сохраняя route_snapshot."""
        m.Approval.objects.filter(pk=pk).update(status=status, updated_at=timezone.now())

    def update_step(self, pk: str, values: dict) -> None:
        """Применяет решение уже заблокированного родителя."""
        m.ApprovalStep.objects.filter(pk=pk).update(**values, updated_at=timezone.now())

    def my_tasks(self, actor: Actor) -> dict:
        """Выдаёт только назначения текущего пользователя, включая завершённые."""
        query = m.ApprovalStep.objects.filter(
            assignee_id=actor.id, approval__candidate__deleted_at__isnull=True
        ).select_related("approval__candidate__vacancy")
        approvals = [
            {
                **dto(row, STEP_FIELDS),
                "kind": row.approval.kind,
                "process_status": row.approval.status,
                "candidate_name": row.approval.candidate.full_name,
                "candidate_id": str(row.approval.candidate_id),
                "vacancy_title": row.approval.candidate.vacancy.title,
            }
            for row in query.order_by("-created_at")[:1000]
        ]
        interviews = [
            {
                **dto(row, "id candidate_id starts_at ends_at status kind"),
                "candidate_name": row.candidate.full_name,
                "vacancy_title": row.candidate.vacancy.title,
            }
            for row in m.Interview.objects.filter(
                interviewer_id=actor.id, candidate__deleted_at__isnull=True
            )
            .select_related("candidate__vacancy")
            .order_by("starts_at")[:1000]
        ]
        return {"approvals": approvals, "interviews": interviews}

    def offer(self, candidate_id: str) -> dict | None:
        """Один актуальный оффер на кандидата."""
        row = m.Offer.objects.filter(candidate_id=candidate_id).first()
        return dto(row, OFFER_FIELDS) if row else None

    def save_offer(self, candidate_id: str, values: dict) -> dict:
        """Сохраняет оффер; уникальная связь защищает от повторного создания."""
        row, _ = m.Offer.objects.get_or_create(candidate_id=candidate_id)
        for key, value in values.items():
            setattr(row, key, value)
        row.save()
        return dto(row, OFFER_FIELDS)

    def hire(self, candidate_id: str) -> dict | None:
        """Карточка выхода, если она создана подписанием или стажировкой."""
        row = m.NewHire.objects.filter(candidate_id=candidate_id).first()
        if not row:
            return None
        it = m.ITRequest.objects.filter(hire=row).first()
        return {
            **dto(row, HIRE_FIELDS),
            "checklist": [
                dto(item, CHECK_FIELDS) for item in row.checklist.order_by("deadline", "created_at")
            ],
            "it_request": dto(it, "id hire_id status data completed_by_id") if it else None,
        }

    def save_hire(self, candidate_id: str, values: dict) -> dict:
        """Создаёт либо обновляет одну карточку без обнуления существующего чек-листа."""
        row = m.NewHire.objects.filter(candidate_id=candidate_id).first() or m.NewHire(
            candidate_id=candidate_id
        )
        for key, value in values.items():
            setattr(row, key, value)
        row.save()
        return self.hire(candidate_id)

    def checklist(self, hire_id: str, values: dict, pk=None) -> None:
        """Сохраняет пункт или его отметку с автором."""
        if pk:
            m.ChecklistItem.objects.filter(pk=pk, hire_id=hire_id).update(**values)
        else:
            m.ChecklistItem.objects.get_or_create(
                hire_id=hire_id,
                key=values["key"],
                defaults={key: value for key, value in values.items() if key != "key"},
            )

    def it_request(self, hire_id: str, values: dict) -> dict:
        """Идемпотентно создаёт черновик либо меняет существующий статус."""
        row = m.ITRequest.objects.filter(hire_id=hire_id).first() or m.ITRequest(hire_id=hire_id)
        for key, value in values.items():
            setattr(row, key, value)
        row.save()
        return dto(row, "id hire_id status data completed_by_id")

    def hires(self, actor: Actor) -> list[dict]:
        """Минимальные данные выхода; IT не получает анкеты и отчёты СБ."""
        if actor.allows("it_execute"):
            query = m.NewHire.objects.filter(itrequest__status="sent")
        else:
            query = m.NewHire.objects.filter(candidate__vacancy__in=vacancy_scope(actor))
        return [
            {
                **dto(row, HIRE_FIELDS),
                "name": row.candidate.full_name,
                "vacancy_title": row.candidate.vacancy.title,
                "vacancy_id": str(row.candidate.vacancy_id),
                "hire": self.hire(str(row.candidate_id)),
            }
            for row in query.select_related("candidate__vacancy").order_by("start_date")[:1000]
        ]

    def reserve(self, actor: Actor) -> list[dict]:
        """Показывает резерв только в доступной области вакансий."""
        return [
            {
                **dto(row, RESERVE_FIELDS),
                "name": row.candidate.full_name,
                "position": row.original_vacancy.title,
            }
            for row in m.ReserveEntry.objects.filter(
                active=True,
                candidate__deleted_at__isnull=True,
                original_vacancy__in=vacancy_scope(actor),
            ).select_related("candidate", "original_vacancy")
        ]

    def save_reserve(self, candidate_id: str, values: dict) -> None:
        """Обновляет одну запись резерва, сохраняя исходную вакансию."""
        row, _ = m.ReserveEntry.objects.get_or_create(candidate_id=candidate_id, defaults=values)
        for key, value in values.items():
            setattr(row, key, value)
        row.save()

    def deactivate_reserve(self, candidate_id: str) -> None:
        """Отменяет активность существующей рекомендации, не создавая новую запись."""
        m.ReserveEntry.objects.filter(candidate_id=candidate_id).update(active=False)

    def personnel_event(self, hire_id: str, kind: str, payload: dict) -> None:
        """Сохраняет единственное кадровое событие; сеть без контракта не вызывается."""
        m.PersonnelEvent.objects.get_or_create(
            key=f"{hire_id}:{kind}", defaults={"hire_id": hire_id, "kind": kind, "payload": payload}
        )

    def erase(self, candidate_id: str) -> list[str]:
        """Удаляет содержимое персональных записей с сохранением обезличенной истории процесса."""
        external_id = (
            m.Candidate.objects.filter(pk=candidate_id)
            .values_list("external_response_id", flat=True)
            .first()
        )
        tombstone = (
            "erased:" + hashlib.sha256(external_id.encode()).hexdigest()
            if external_id and external_id.startswith("hh:")
            else None
        )
        documents = list(
            m.Document.objects.filter(candidate_id=candidate_id).values_list("path", flat=True)
        )
        m.Document.objects.filter(candidate_id=candidate_id).update(
            active=False, original_name="Удалено", path="", extracted={}
        )
        m.Interview.objects.filter(candidate_id=candidate_id).update(
            answers={}, scores={}, external_ids={}, status="cancelled"
        )
        m.Assignment.objects.filter(candidate_id=candidate_id).update(snapshot={}, evaluation={})
        m.ReserveEntry.objects.filter(candidate_id=candidate_id).update(
            active=False, comment="Удалено по запросу"
        )
        hires = m.NewHire.objects.filter(candidate_id=candidate_id)
        m.PersonnelEvent.objects.filter(hire__in=hires).update(payload={}, status="cancelled")
        m.ITRequest.objects.filter(hire__in=hires).update(data={})
        hires.update(tasks="", final_comment="", frd={}, status="erased")
        m.Opinion.objects.filter(candidate_id=candidate_id).update(comment="Удалено по запросу")
        m.Offer.objects.filter(candidate_id=candidate_id).update(data={})
        m.Delivery.objects.filter(candidate_id=candidate_id).update(
            recipient="erased@example.invalid", subject="Удалено", body="", document_ids=[]
        )
        m.Approval.objects.filter(candidate_id=candidate_id).update(payload_snapshot={})
        m.ApprovalStep.objects.filter(approval__candidate_id=candidate_id).update(
            comment="Удалено по запросу"
        )
        objects = {
            candidate_id,
            *(
                str(pk)
                for pk in m.ApprovalStep.objects.filter(
                    approval__candidate_id=candidate_id
                ).values_list("id", flat=True)
            ),
        }
        for model in (
            m.Interview,
            m.Assignment,
            m.Opinion,
            m.Offer,
            m.Approval,
            m.Document,
            m.NewHire,
        ):
            objects.update(
                str(pk)
                for pk in model.objects.filter(candidate_id=candidate_id).values_list(
                    "id", flat=True
                )
            )
        m.AuditEvent.objects.filter(object_id__in=objects).update(
            description="Содержание удалено по запросу", changes={}
        )
        m.Candidate.objects.filter(pk=candidate_id).update(
            full_name="Удалено по запросу",
            source="",
            submission_id=None,
            email="",
            phone="",
            questionnaire={},
            ai_suggestions={},
            confirmed_fields=[],
            stop_factors=[],
            stop_explanation="",
            screening={},
            shift_budget={},
            external_response_id=tombstone,
            deleted_at=timezone.now(),
        )
        m.Job.objects.filter(
            Q(payload__candidate_id=candidate_id)
            | Q(
                payload__delivery_id__in=[
                    str(pk)
                    for pk in m.Delivery.objects.filter(candidate_id=candidate_id).values_list(
                        "id", flat=True
                    )
                ]
            )
            | Q(
                payload__interview_id__in=[
                    str(pk)
                    for pk in m.Interview.objects.filter(candidate_id=candidate_id).values_list(
                        "id", flat=True
                    )
                ]
            )
            | Q(
                payload__approval_id__in=[
                    str(pk)
                    for pk in m.Approval.objects.filter(candidate_id=candidate_id).values_list(
                        "id", flat=True
                    )
                ]
            )
            | Q(
                payload__document_id__in=[
                    str(row.id) for row in m.Document.objects.filter(candidate_id=candidate_id)
                ]
            )
        ).update(status="cancelled", result={}, payload={})
        return documents
