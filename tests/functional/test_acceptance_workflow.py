# tests/functional/test_acceptance_workflow.py
"""Проверки пересечений между снимками справочника, назначениями, интервью и выходом."""

from datetime import timedelta
from io import BytesIO

import pytest
from django.utils import timezone

from core import container
from domain.common import BusinessError
from persistence_app import models as m


def test_directory_template_resolves_employee_only_at_start(team, candidate):
    """Один источник маршрута для будущих вакансий, отсутствие пользователя блокирует старт."""
    directory = container.directory_service()
    recruitment = container.recruitment_service()
    vacancy = candidate["vacancy"]
    pk = vacancy["id"]
    route = [dict(s) for s in vacancy["route"]]
    person = m.Employee.objects.create(
        full_name="Тестовый руководитель", external_key="manual:test-manager"
    )
    route[1].update(assignee_id="", employee_id=str(person.pk), role_name="Начальник отдела")
    directory.save(
        team.hr.actor, "routes", {"position_id": vacancy["position_id"], "data": {"route": route}}
    )
    assert directory.list(team.hr.actor, "routes")[0]["route"][1]["employee_id"] == str(person.pk)
    future = recruitment.create_vacancy(
        team.customer.actor, {"unit_id": vacancy["unit_id"], "position_id": vacancy["position_id"]}
    )
    assert future["route_version"] == 2 and future["route"] == route
    assert (
        recruitment.vacancy(team.hr.actor, pk)["route"][1]["assignee_id"] == team.manager.actor.id
    )
    recruitment.update_vacancy(team.hr.actor, pk, {"route": route})
    flow = container.workflow_service()
    with pytest.raises(BusinessError, match="пользователя"):
        flow.submit(team.hr.actor, candidate["id"], "candidate", {})
    team.manager.user.employee = person
    team.manager.user.save(update_fields=["employee"])
    approval = flow.submit(team.hr.actor, candidate["id"], "candidate", {})
    assert [s["assignee_id"] for s in approval["steps"]] == [
        team.manager.actor.id,
        team.director.actor.id,
    ]
    assert flow.tasks(team.manager.actor)["approvals"][0]["status"] == "ready"
    assert not flow.tasks(team.hr.actor)["approvals"]
    assert flow.tasks(team.hr.actor)["interviews"]
    flow.decide(
        team.manager.actor, approval["id"], approval["steps"][0]["id"], "approved", "Подтверждаю"
    )
    assert flow.tasks(team.manager.actor)["approvals"][0]["status"] == "approved"


def test_interviews_screening_and_reserve(team, candidate):
    """Сохраняет независимые ответы и средние, проверяет отчёт СБ, резерв и аналитику."""
    svc = container.recruitment_service()
    flow = container.workflow_service()
    actor = team.hr.actor
    pk = candidate["id"]
    vacancy = candidate["vacancy_id"]
    question = svc.save_question(actor, vacancy, {"text": "Синтетический вопрос"})
    now = timezone.now() + timedelta(days=1)
    interview = svc.schedule_interview(
        actor,
        pk,
        {
            "interviewer_id": team.manager.actor.id,
            "kind": "technical",
            "starts_at": now.isoformat(),
            "ends_at": (now + timedelta(hours=1)).isoformat(),
        },
    )
    with pytest.raises(BusinessError, match="от 1 до 5"):
        svc.complete_interview(
            team.manager.actor, pk, interview["id"], {"scores": {"Чтение чертежей": 6}}
        )
    svc.complete_interview(
        team.manager.actor,
        pk,
        interview["id"],
        {"answers": {question["id"]: "Проверенный ответ"}, "scores": {"Чтение чертежей": 2}},
    )
    reopened = svc.candidate(actor, pk)
    assert len(reopened["interviews"]) == 2 and reopened["skill_scores"][0]["average"] == 3
    assert (
        reopened["interviews"][0]["answers"] == {}
        and reopened["interviews"][1]["answers"][question["id"]] == "Проверенный ответ"
    )
    svc.update_candidate(
        actor, pk, {"stop_factors": ["Тестовый фактор"], "screening_required": True}
    )
    with pytest.raises(BusinessError, match="пояснения"):
        flow.submit(actor, pk, "candidate", {})
    svc.update_candidate(
        actor,
        pk,
        {
            "stop_factors": ["Тестовый фактор"],
            "stop_explanation": "Проверено",
            "screening_required": True,
        },
    )
    with pytest.raises(BusinessError, match="отчёт СБ"):
        flow.submit(actor, pk, "candidate", {})
    doc = svc.upload(
        actor, vacancy, pk, "screening", BytesIO(b"%PDF-1.4 synthetic"), "screening.pdf"
    )
    container.notification_service().confirm_screening(actor, pk, doc["id"], "Оригинал проверен")
    assert not svc.candidate(actor, pk)["blockers"]
    flow.reserve_action(actor, pk, "reserve", "По решению HR")
    report = container.report_service()
    assert report.reserve_matches(actor, vacancy)[0]["candidate_id"] == pk
    original = m.Vacancy.objects.get(pk=vacancy)
    m.Position.objects.filter(pk=original.position_id).update(embedding=[1.0, 0.0])
    similar = svc.create_vacancy(
        team.customer.actor,
        {"unit_id": str(original.unit_id), "title": "Смежная синтетическая должность"},
    )
    assert report.reserve_matches(actor, similar["id"], [0.98, 0.02])[0]["candidate_id"] == pk

    assert (
        sum(
            r["count"]
            for r in report.statistics(actor, {})["candidates"]
            if r["status"] == "reserve"
        )
        == 1
    )
    flow.reserve_action(actor, pk, "return", "Возвращён в подбор")
    assert svc.candidate(actor, pk)["status"] == "interview" and not report.reserve_matches(
        actor, vacancy
    )


def test_assignment_snapshot_and_it_template_inheritance(team, vacancy, candidate):
    """Снятие вложения сохраняет выданный оригинал, вакансия наследует выбранный IT-шаблон."""
    actor = team.hr.actor
    svc = container.recruitment_service()
    directory = container.directory_service()
    template = directory.save(
        actor,
        "it_templates",
        {
            "name": "Тестовый комплект",
            "data": {"hardware": ["Монитор"], "software": "Прежний текст"},
            "active": True,
        },
    )
    directory.save(
        actor, "positions", {"profile": {"it_template_id": template["id"]}}, vacancy["position_id"]
    )
    result = svc.create_vacancy(
        team.customer.actor, {"position_id": vacancy["position_id"], "unit_id": vacancy["unit_id"]}
    )
    assert result["it_template"] == template["data"] and result["profile"]["skills"]
    doc = svc.upload(actor, vacancy["id"], None, "test_task", BytesIO(b"%PDF-1.4 demo"), "task.pdf")
    svc.update_vacancy(
        actor,
        vacancy["id"],
        {"test_task": {"days": 7, "criteria": "Проверяем", "document_ids": [doc["id"]]}},
    )
    svc.complete_interview(
        actor, candidate["id"], candidate["interviews"][0]["id"], {"scores": {}, "answers": {}}
    )
    svc.discard_document(actor, vacancy["id"], doc["id"], "test_task")
    assignment = svc.candidate(actor, candidate["id"])["assignments"][0]
    assert assignment["snapshot"]["document_ids"] == [doc["id"]] and assignment["deadline"]
    svc.upload(
        actor,
        vacancy["id"],
        candidate["id"],
        "test_answer",
        BytesIO(b"%PDF-1.4 answer"),
        "answer.pdf",
    )
    res = container.notification_service().evaluate_assignment(
        actor, candidate["id"], {"score": 4, "comment": "Проверено"}
    )
    assert res["status"] == "evaluated" and res["evaluation"]["score"] == 4


def test_internship_probation_and_shift(team, candidate):
    """Два разных участника завершают стажировку, кадровый выход и итог ИС."""
    flow = container.workflow_service()
    pk = candidate["id"]
    actor = team.hr.actor
    now = timezone.localdate()
    for kind, payload in (
        (
            "internship",
            {
                "start_date": str(now - timedelta(days=16)),
                "end_date": str(now - timedelta(days=2)),
                "tasks": "Тестовые задачи",
            },
        ),
        ("employment", {}),
        ("probation", {"decision": "passed", "comment": "Тестовый итог"}),
    ):
        approval = flow.submit(
            team.personnel.actor if kind == "probation" else actor, pk, kind, payload
        )
        for step, who in zip(approval["steps"], (team.manager, team.director), strict=True):
            flow.decide(who.actor, approval["id"], step["id"], "approved", "Тестовое решение")
        if kind == "internship":
            assert m.NewHire.objects.get(candidate_id=pk).status == "internship"
    assert m.NewHire.objects.get(candidate_id=pk).status == "passed"
    svc = container.recruitment_service()
    assert not svc.board(actor, {"mode": "shift"})
    svc.update_vacancy(actor, candidate["vacancy_id"], {"employment_type": "shift"})
    assert [v["id"] for v in svc.board(actor, {"mode": "shift"})] == [candidate["vacancy_id"]]
    other = svc.create_candidate(
        actor, candidate["vacancy_id"], {"full_name": "Синтетическая вахта"}
    )
    budget = {
        "start": str(now),
        "end": str(now + timedelta(days=15)),
        "hours": 160,
        "rate": "200",
        "tickets_in": "100",
    }
    saved = flow.save_budget(actor, other["id"], budget)
    assert saved["calculation"]["days"] == 15
    approval = flow.submit(
        actor,
        other["id"],
        "shift",
        {
            **budget,
            "economist_id": team.economist.actor.id,
            "executive_id": team.executive.actor.id,
        },
    )
    assert [s["role"] for s in approval["steps"]] == ["economist", "executive"]
    for step, who in zip(approval["steps"], (team.economist, team.executive), strict=True):
        flow.decide(who.actor, approval["id"], step["id"], "approved", "Бюджет проверен")
    assert m.Approval.objects.get(pk=approval["id"]).status == "approved"
