# tests/functional/test_workflow.py
"""Основной путь подбора и критичные запреты проверяются через реальные repositories и БД."""

import pytest

from core import container
from domain.common import BusinessError
from persistence_app.models import (
    Approval,
    Assignment,
    Candidate,
    ChecklistItem,
    ITRequest,
    Job,
    NewHire,
    Offer,
    Position,
)


def test_claim_is_not_overwritten(team, vacancy):
    """Другой HR не может забрать уже назначенную вакансию."""
    with pytest.raises(BusinessError) as error:
        container.recruitment_service().claim(team.other_hr.actor, vacancy["id"])
    assert error.value.code == "already_claimed"


def test_vacancy_uses_profile_snapshot(team, vacancy):
    """Правка справочника не меняет уже созданный профиль вакансии."""
    svc = container.recruitment_service()
    position = Position.objects.get(pk=vacancy["position_id"])
    card = svc.vacancy(team.hr.actor, vacancy["id"])
    for field in ("soft_skills", "skills", "questions"):
        assert card["profile"][field] == position.profile[field]
    assert card["questions"][0]["text"] == position.profile["questions"][0]["text"]
    svc.update_vacancy(
        team.hr.actor, vacancy["id"], {"profile": {"soft_skills": ["Только для вакансии"]}}
    )
    position.refresh_from_db()
    assert position.profile["soft_skills"] == ["Работа в команде"]
    Position.objects.filter(pk=vacancy["position_id"]).update(
        profile={"duties": "Новые обязанности"}
    )
    assert (
        container.recruitment_service().vacancy(team.hr.actor, vacancy["id"])["profile"]["duties"]
        == "Тестовые обязанности"
    )


def test_blockers_and_opinion_comment(team, vacancy):
    """Прямой вызов не обходит неполную анкету и отсутствие HR-интервью."""
    candidate = container.recruitment_service().create_candidate(
        team.hr.actor, vacancy["id"], {"full_name": "Неполная синтетическая анкета"}
    )
    with pytest.raises(BusinessError) as error:
        container.workflow_service().submit(team.hr.actor, candidate["id"], "candidate", {})
    assert error.value.code == "approval_blockers"
    with pytest.raises(BusinessError):
        container.recruitment_service().opinion(
            team.hr.actor, candidate["id"], {"decision": "recommend", "comment": " "}
        )
    assert Approval.objects.count() == 0


def test_decision_is_assigned_and_cannot_repeat(team, candidate):
    """Даже суперпользователь не голосует за чужого участника и не повторяет завершённый шаг."""
    service = container.workflow_service()
    approval = service.submit(team.hr.actor, candidate["id"], "candidate", {})
    first = approval["steps"][0]["id"]
    with pytest.raises(BusinessError) as error:
        service.decide(team.admin.actor, approval["id"], first, "approved", "Чужое решение")
    assert error.value.status == 403
    service.decide(team.manager.actor, approval["id"], first, "approved", "Проверено")
    with pytest.raises(BusinessError) as error:
        service.decide(team.manager.actor, approval["id"], first, "approved", "Повтор")
    assert error.value.status == 409


def test_revoke_before_next_start_and_reject_after_start(team, candidate):
    """Отзыв работает до начала следующего этапа; дальнейший старт блокирует его."""
    service = container.workflow_service()
    approval = service.submit(team.hr.actor, candidate["id"], "candidate", {})
    first, second = approval["steps"]
    service.decide(team.manager.actor, approval["id"], first["id"], "approved", "Проверено")
    result = service.revoke(team.manager.actor, approval["id"], first["id"], "Нужна правка")
    assert result["steps"][0]["status"] == "ready"
    assert result["steps"][1]["status"] == "waiting"
    service.decide(team.manager.actor, approval["id"], first["id"], "approved", "Проверено снова")
    service.start_step(team.director.actor, approval["id"], second["id"])
    with pytest.raises(BusinessError) as error:
        service.revoke(team.manager.actor, approval["id"], first["id"], "Поздний отзыв")
    assert error.value.code == "next_started"


def test_active_route_does_not_change(team, candidate):
    """Новая версия маршрута вакансии не меняет участников текущего согласования."""
    service = container.workflow_service()
    approval = service.submit(team.hr.actor, candidate["id"], "candidate", {})
    container.recruitment_service().update_vacancy(
        team.hr.actor,
        candidate["vacancy_id"],
        {
            "route": [
                {
                    "title": "Новый финал",
                    "assignee_id": team.admin.actor.id,
                    "role": "director",
                    "required": True,
                }
            ]
        },
    )
    assert (
        service.candidate_processes(team.hr.actor, candidate["id"])["approvals"][0][
            "route_snapshot"
        ]
        == approval["route_snapshot"]
    )


def test_assignment_is_created_once(team, vacancy, candidate):
    """Повтор завершения интервью не дублирует тестовое задание."""
    service = container.recruitment_service()
    service.update_vacancy(
        team.hr.actor,
        vacancy["id"],
        {"test_task": {"days": 7, "criteria": "Синтетические критерии", "document_ids": []}},
    )
    interview = candidate["interviews"][0]
    for _ in range(2):
        service.complete_interview(
            team.hr.actor, candidate["id"], interview["id"], {"answers": {}, "scores": {}}
        )
    assert Assignment.objects.filter(candidate_id=candidate["id"]).count() == 1


def test_offer_sign_is_atomic_and_idempotent(team, approved_candidate, monkeypatch):
    """Путь оффера проверяет реальные состояния; SMTP подменён и не считается live-тестом."""
    candidate = approved_candidate
    workflow = container.workflow_service()
    values = {
        "manager": "Синтетический Руководитель",
        "manager_genitive": "Синтетического Руководителя",
        "office": "Синтетический офис",
        "schedule": "5/2",
        "start_date": "2026-12-31",
        "category": "1",
        "work_mode": "onsite",
        "salary_probation": "100000",
        "salary_after": "110000",
        "summary": "Документированные ответы проверены HR",
        "summary_confirmed": True,
    }
    offer = workflow.save_offer(team.hr.actor, candidate["id"], values)
    assert offer["data"]["salary_override"] is False
    approval = workflow.submit(team.hr.actor, candidate["id"], "offer", {})
    workflow.decide(
        team.director.actor,
        approval["id"],
        approval["steps"][0]["id"],
        "approved",
        "Условия утверждены",
    )
    with pytest.raises(BusinessError):
        workflow.sign_offer(team.hr.actor, candidate["id"])
    notification = container.notification_service()
    export = notification.export_offer(team.hr.actor, candidate["id"], "docx")
    container.job_service().execute(export["id"])
    export_result = Job.objects.get(pk=export["id"])
    assert export_result.status == "succeeded", export_result.error_code
    delivery = notification.send(
        team.hr.actor,
        candidate["id"],
        "offer",
        {"document_id": export_result.result["document_id"]},
    )
    job_service = container.job_service()
    monkeypatch.setattr(
        job_service.integrations,
        "runtime",
        lambda slug: (
            {
                "enabled": True,
                "notifications_enabled": True,
                "email_notifications_enabled": True,
                "test_mode": True,
            },
            {},
        ),
    )
    sent = []
    monkeypatch.setattr(job_service.smtp, "send", lambda *args: sent.append(args))
    email_job = Job.objects.get(key="email:" + delivery["id"])
    job_service.execute(str(email_job.id))
    job_service.execute(str(email_job.id))
    assert len(sent) == 1
    assert Offer.objects.get(candidate_id=candidate["id"]).status == "sent"
    container.recruitment_service().update_vacancy(
        team.hr.actor,
        candidate["vacancy_id"],
        {"it_template": {"software": ["Тестовый редактор"], "hardware": ["Монитор"]}},
    )
    first = workflow.sign_offer(team.hr.actor, candidate["id"])
    second = workflow.sign_offer(team.hr.actor, candidate["id"])
    assert first["id"] == second["id"]
    assert first["probation_end"] == "2027-03-31"
    assert NewHire.objects.count() == ITRequest.objects.count() == 1
    request = ITRequest.objects.get()
    assert (
        request.status == "draft"
        and request.data["software"] == ["Тестовый редактор"]
        and request.data["start_date"] == first["start_date"]
    )
    workflow.it_action(team.hr.actor, candidate["id"], "send", request.data)
    workflow.it_action(team.it.actor, candidate["id"], "complete", {})
    assert ChecklistItem.objects.get(hire_id=first["id"], key="it").completed_at
    assert ChecklistItem.objects.count() == 9
    assert Candidate.objects.get(pk=candidate["id"]).status == "start"
    # Заявка на два сотрудника не закрывается после одного подписания.
    assert (
        container.recruitment_service().vacancy(team.hr.actor, candidate["vacancy_id"])["status"]
        != "closed"
    )


def test_salary_override_requires_economist(team, approved_candidate):
    """Отклонение от матрицы невозможно согласовать одним голосом ГД."""
    candidate, service = approved_candidate, container.workflow_service()
    service.save_offer(
        team.hr.actor,
        candidate["id"],
        {
            "manager": "Руководитель",
            "manager_genitive": "Руководителя",
            "office": "Офис",
            "schedule": "5/2",
            "start_date": "2027-01-01",
            "category": "1",
            "work_mode": "onsite",
            "salary_probation": "120000",
            "salary_after": "130000",
            "summary": "Проверено",
            "summary_confirmed": True,
        },
    )
    with pytest.raises(BusinessError):
        service.submit(team.hr.actor, candidate["id"], "offer", {})
    approval = service.submit(
        team.hr.actor, candidate["id"], "offer", {"economist_id": team.economist.actor.id}
    )
    assert [step["role"] for step in approval["steps"]] == ["economist", "director"]
