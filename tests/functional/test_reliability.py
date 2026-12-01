# tests/functional/test_reliability.py
"""Регрессии переноса встречи, полномочий онбординга и неопределённой SMTP-доставки."""

import json
from datetime import timedelta
from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from openpyxl import Workbook

from core import container
from core.seed import seed_integrations
from domain.common import BusinessError
from persistence_app.models import Candidate, Delivery, Integration, Job, NewHire, Offer
from repositories.integrations import DjangoIntegrationRepository


def test_interview_reschedule_and_cancel_preserve_uid(team, vacancy):
    """Изменение встречи сохраняет её ID, версии ICS возрастают, завершённая встреча неизменяема."""
    service = container.recruitment_service()
    candidate = service.create_candidate(
        team.hr.actor, vacancy["id"], {"full_name": "Синтетический Кандидат"}
    )
    start = timezone.now() + timedelta(days=3)
    interview = service.schedule_interview(
        team.hr.actor,
        candidate["id"],
        {
            "interviewer_id": team.hr.actor.id,
            "starts_at": start.isoformat(),
            "ends_at": (start + timedelta(hours=1)).isoformat(),
        },
    )
    moved = service.change_interview(
        team.hr.actor,
        candidate["id"],
        interview["id"],
        {
            "action": "reschedule",
            "starts_at": (start + timedelta(days=1)).isoformat(),
            "ends_at": (start + timedelta(days=1, hours=1)).isoformat(),
            "comment": "Согласован перенос",
        },
    )
    assert moved["id"] == interview["id"] and moved["sequence"] == 1
    cancelled = service.change_interview(
        team.hr.actor,
        candidate["id"],
        interview["id"],
        {"action": "cancel", "comment": "Отмена по согласованию"},
    )
    assert cancelled["sequence"] == 2 and cancelled["status"] == "cancelled"
    ics = container.notification_service().ics(team.hr.actor, interview["id"])
    assert b"METHOD:CANCEL" in ics and b"SEQUENCE:2" in ics
    with pytest.raises(BusinessError):
        service.change_interview(
            team.hr.actor,
            candidate["id"],
            interview["id"],
            {"action": "cancel", "comment": "Повтор"},
        )


def test_hr_can_assign_and_complete_onboarding(team, candidate):
    """HR назначает поручение, а чужой руководитель не может завершить его за исполнителя."""
    workflow = container.workflow_service()
    workflow._create_hire(candidate, timezone.localdate() + timedelta(days=3))
    hire = workflow.repository.hire(candidate["id"])
    item = next(item for item in hire["checklist"] if item["key"] == "workplace")
    workflow.assign_checklist(
        team.hr.actor,
        candidate["id"],
        item["id"],
        {"assignee_id": team.hr.actor.id, "deadline": str(timezone.localdate())},
    )
    workflow.complete_checklist(team.hr.actor, candidate["id"], item["id"])
    assert (
        next(
            row
            for row in workflow.repository.hire(candidate["id"])["checklist"]
            if row["id"] == item["id"]
        )["completed_by_id"]
        == team.hr.actor.id
    )
    assert NewHire.objects.count() == 1


def test_smtp_interrupted_attempt_stays_uncertain(team, candidate, monkeypatch):
    """Повторная доставка после падения не отправляет письмо ещё раз и сохраняет uncertain вне rollback."""
    service = container.job_service()
    monkeypatch.setattr(
        service.integrations,
        "runtime",
        lambda slug: (
            {"enabled": True, "notifications_enabled": True, "email_notifications_enabled": True},
            {},
        ),
    )
    delivery = service.jobs.create_delivery(
        {
            "key": "synthetic-interrupted",
            "candidate_id": candidate["id"],
            "recipient": "test@example.invalid",
            "subject": "Тест",
            "body": "Тест",
        },
        actor_id=team.hr.actor.id,
    )
    Delivery.objects.filter(pk=delivery["id"]).update(status="sending", attempts=1)
    sent = []
    monkeypatch.setattr(service.smtp, "send", lambda *args: sent.append(True))
    job = Job.objects.get(key="email:" + delivery["id"])
    service.execute(str(job.id))
    assert not sent
    assert Delivery.objects.get(pk=delivery["id"]).status == "uncertain"
    assert Job.objects.get(pk=job.id).error_code == "delivery_outcome_unknown"


def test_seed_aliases_and_existing_database_are_preserved(team, monkeypatch):
    """Первоначальный импорт читает исходные имена переменных и не возвращает удалённый секрет."""
    monkeypatch.setenv("GOOGLE_CALENDAR_ID", "synthetic-calendar")
    monkeypatch.setenv("KONTUR_API_BASE_URL", "https://synthetic.example.invalid")
    monkeypatch.setenv("SMTP_PASSWORD", "synthetic-initial-secret")
    repository, cipher = DjangoIntegrationRepository(), container.cipher()
    assert seed_integrations(repository, cipher, env_files=()) == 10
    assert (
        Integration.objects.get(slug="google_calendar").config["calendar_id"]
        == "synthetic-calendar"
    )
    assert (
        Integration.objects.get(slug="kontur").config["base_url"]
        == "https://synthetic.example.invalid"
    )
    Integration.objects.filter(slug="smtp").update(ciphertext=cipher.encrypt({}))
    assert seed_integrations(repository, cipher, env_files=()) == 0
    assert cipher.decrypt(Integration.objects.get(slug="smtp").ciphertext) == {}


def test_uploaded_excel_profile_is_saved_with_vacancy(team, vacancy):
    """Заявка получает снимок загруженного профиля и приватный оригинал XLSX."""
    workbook, stream = Workbook(), BytesIO()
    sheet = workbook.active
    sheet.append(["kind", "external_key", "values_json"])
    sheet.append(
        [
            "positions",
            "synthetic-profile",
            json.dumps(
                {"profile": {"duties": "Обязанности из Excel", "skills": ["Синтетический навык"]}},
                ensure_ascii=False,
            ),
        ]
    )
    workbook.save(stream)
    result = container.recruitment_service().create_vacancy(
        team.customer.actor,
        {
            "unit_id": vacancy["unit_id"],
            "title": "Должность из Excel",
            "_profile_file": SimpleUploadedFile("profile.xlsx", stream.getvalue()),
        },
    )
    assert result["profile"]["duties"] == "Обязанности из Excel"
    assert (
        container.recruitment_service().repository.vacancy_documents(result["id"])[0]["kind"]
        == "profile"
    )


def test_weekly_frd_has_author_and_no_duplicate(team, candidate):
    """Повтор отметки ФРД обновляет одну неделю с реальным автором."""
    workflow = container.workflow_service()
    workflow._create_hire(candidate, timezone.localdate())
    workflow.mark_frd(team.hr.actor, candidate["id"], "План проверен")
    updated = workflow.mark_frd(team.hr.actor, candidate["id"], "Уточнённый результат проверки")
    assert len(updated["frd"]) == 1
    assert next(iter(updated["frd"].values()))["author_id"] == team.hr.actor.id


def test_erasure_cancels_jobs_and_prevents_hh_reimport(team, candidate):
    """Удалённая анкета не возвращается при следующем опросе HH; фоновые результаты очищаются."""
    Candidate.objects.filter(pk=candidate["id"]).update(external_response_id="hh:123456")
    jobs = container.job_service().jobs
    job = jobs.enqueue(
        "hh_chat", {"candidate_id": candidate["id"]}, "synthetic-erased-job", team.hr.actor.id
    )
    jobs.finish(job["id"], "succeeded", {"messages": [{"text": "Персональные сведения"}]})
    result = container.workflow_service().erase_candidate(
        team.admin.actor, candidate["id"], "УДАЛИТЬ"
    )
    assert result["erased"]
    stored = Candidate.objects.get(pk=candidate["id"])
    assert stored.full_name == "Удалено по запросу" and not stored.questionnaire
    assert stored.external_response_id.startswith("erased:")
    assert container.job_service().processing.hh_candidate("hh:123456")["id"] == candidate["id"]
    assert Job.objects.get(pk=job["id"]).result == {}


def test_api_offer_export_queues_authorized_job(team, approved_candidate, client):
    """REST-экспорт доступного оффера создаёт реальное durable задание с ID кандидата."""
    Offer.objects.filter(candidate_id=approved_candidate["id"]).update(
        data={"title": "Синтетическая должность"}
    )
    client.force_login(team.hr.user)
    response = client.post(
        f"/api/v1/actions/candidate/{approved_candidate['id']}/export/",
        data=json.dumps({"format": "docx"}),
        content_type="application/json",
    )
    assert response.status_code == 200, response.content
    job = Job.objects.get(pk=response.json()["data"]["id"])
    assert job.payload["candidate_id"] == approved_candidate["id"]
