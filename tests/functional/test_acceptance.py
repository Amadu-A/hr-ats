# tests/functional/test_acceptance.py
"""Приёмочные регрессии на синтетических данных без сетевых вызовов и писем сотрудникам."""

import json
from io import BytesIO
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from openpyxl import load_workbook

from application.organization import OrganizationSnapshot
from core import container
from domain.common import BusinessError
from interface.templatetags.ats import counted
from persistence_app import models as m


def guid(n):
    """Возвращает воспроизводимый синтетический GUID."""
    return str(UUID(int=n))


def snapshot():
    """Два одноимённых отдела, одна должность в обоих и два однофамильца."""
    return {
        "departments": [
            {"id": guid(1), "name": "Тестовый отдел", "parent_id": None, "manager_id": None},
            {"id": guid(2), "name": "Тестовый отдел", "parent_id": guid(1), "manager_id": guid(8)},
        ],
        "positions": [
            {"id": guid(4), "name": "Тестовый специалист", "department_id": guid(d)} for d in (1, 2)
        ],
        "employees": [
            {
                "id": guid(e),
                "full_name": "Тестовый сотрудник",
                "position_id": guid(4),
                "department_id": guid(d),
                "email": None,
                "is_active": True,
            }
            for e, d in ((7, 1), (8, 2))
        ],
    }


def test_organization_preview_apply_move_and_rollback(team, vacancy, monkeypatch):
    """Проверяет настоящий путь HTTP-адаптера с синтетическим ответом, транзакцию и подтверждение."""
    svc = container.organization_sync()
    data = snapshot()
    endpoint = "https://127.0.0.1/synthetic-directory"
    svc.integrations.network_policy.config = svc.integrations.network_policy.config.model_copy(
        update={"onec_allowed_hosts": "127.0.0.1", "onec_allowed_networks": "127.0.0.1/32"}
    )
    svc.integrations.repository.initialize("onec", {"enabled": True, "directory_url": endpoint}, "")
    calls = []

    def response(method, url, **kwargs):
        """Возвращает только синтетический снимок вместо реальной сети."""
        calls.append((method, url))
        return SimpleNamespace(content=json.dumps(data).encode())

    monkeypatch.setattr(svc.http, "request", response)
    legacy = m.Unit.objects.get(pk=vacancy["unit_id"])
    data["departments"][0]["name"] = legacy.name
    count = m.Unit.objects.count()
    actor = team.admin.actor
    preview = svc.run(actor)
    assert m.Unit.objects.count() == count
    row = next(item for item in preview["legacy"] if item["id"] == str(legacy.id))
    assert any(ref.get("vacancy_id") == vacancy["id"] for ref in row["links"])
    assert next(i for i in preview["matches"] if i["key"] == "onec:" + guid(1))["options"][0][
        "id"
    ] == str(legacy.id)
    svc.run(actor, digest=preview["digest"], matches={"onec:" + guid(1): str(legacy.id)})
    unit = m.Unit.objects.get(external_key="onec:" + guid(2))
    assert unit.parent_id == legacy.pk and unit.manager.external_key == "onec:" + guid(8)
    assert m.Vacancy.objects.get(pk=vacancy["id"]).unit_id == legacy.id
    assert m.Position.objects.filter(external_key__startswith="onec:").count() == 2
    ids = list(
        m.Employee.objects.filter(external_key__startswith="onec:").values_list("id", flat=True)
    )
    post = m.Position.objects.get(external_key=f"onec:{guid(4)}:{guid(2)}")
    post.profile = {"duties": "Настройки HR"}
    post.save()
    for _ in range(2):
        svc.run(actor, digest=svc.run(actor)["digest"])
    assert set(ids) == set(
        m.Employee.objects.filter(external_key__startswith="onec:").values_list("id", flat=True)
    )
    data["employees"][0]["department_id"] = guid(2)
    data["positions"][1]["name"] = "Новая должность"
    svc.run(actor, digest=svc.run(actor)["digest"])
    post.refresh_from_db()
    assert post.name == "Новая должность" and post.profile["duties"] == "Настройки HR"
    assert m.Employee.objects.get(external_key="onec:" + guid(7)).position_id == post.id
    pre = svc.run(actor)
    data["employees"].pop(0)
    with pytest.raises(BusinessError, match="просмотр"):
        svc.run(actor, digest=pre["digest"])
    with pytest.raises(BusinessError, match="отсутствующих"):
        svc.run(actor, automatic=True)
    svc.run(actor, digest=svc.run(actor)["digest"])
    assert not m.Employee.objects.get(external_key="onec:" + guid(7)).active
    last = svc.integrations.repository.get("onec")["directory_state"]
    data["departments"][0]["parent_id"] = guid(2)
    with pytest.raises(BusinessError, match="Цикл"):
        svc.run(actor, automatic=True)
    assert (
        svc.integrations.repository.get("onec")["directory_state"]["last_success"]
        == last["last_success"]
    )
    assert all(c == ("GET", endpoint) for c in calls)
    for bad in (
        {},
        {**snapshot(), "employees": []},
        {**snapshot(), "positions": [snapshot()["positions"][0]]},
    ):
        with pytest.raises(BusinessError):
            OrganizationSnapshot.parse(json.dumps(bad).encode())


@pytest.mark.parametrize("use_position", [True, False])
def test_customer_survives_bound_form_claim_and_reopen(team, vacancy, client, use_position):
    """Заказчик отличается от автора и HR при обоих способах создания заявки."""
    client.force_login(team.admin.user)
    values = {
        "form": "vacancy",
        "unit_id": vacancy["unit_id"],
        "customer_employee_id": str(team.customer.user.employee_id),
        "headcount": "1",
        "employment_type": "remote",
    }
    if use_position:
        values["position_id"] = vacancy["position_id"]
    else:
        values["title"] = "Синтетическая заявка"
    invalid = client.post("/actions/vacancy/create/", {**values, "headcount": 0})
    assert (
        invalid.status_code == 400
        and invalid.context["form"]["customer_employee_id"].value()
        == values["customer_employee_id"]
    )
    result = client.post("/actions/vacancy/create/", values)
    assert result.status_code == 302
    row = m.Vacancy.objects.get(pk=result.url.split("/")[2])
    assert (
        row.customer_id == team.admin.user.id
        and row.customer_employee_id == team.customer.user.employee_id
    )
    assert row.profile["work_mode"] == "Удалённо"
    for user in (team.customer.user, team.hr.user):
        client.force_login(user)
        assert team.customer.user.employee.full_name in client.get(result.url).content.decode()
    client.post(f"/actions/vacancy/{row.id}/claim/", {"next": "/?mode=action"})
    row.refresh_from_db()
    assert (
        row.hr_id == team.hr.user.id and row.customer_employee_id == team.customer.user.employee_id
    )
    assert team.customer.user.employee.full_name in client.get(result.url).content.decode()
    client.force_login(team.analyst.user)
    missing = client.post("/actions/vacancy/create/", {**values, "customer_employee_id": ""})
    assert missing.status_code == 400 and missing.context["form"].has_error("customer_employee_id")


def test_matrix_audit_permissions_rollback_and_old_history(team, vacancy, client):
    """Проверяет 0, очистку последней суммы, безопасный аудит и откат всей операции."""
    hr, svc = team.hr.actor, container.recruitment_service()
    pk = vacancy["id"]
    client.force_login(team.hr.user)
    url = f"/actions/vacancy/{pk}/update/"
    assert (
        client.post(
            url, {"form": "profile", "employment_type": "remote", "salary_2_remote_after": "0"}
        ).status_code
        == 302
    )
    row = m.Vacancy.objects.get(pk=pk)
    assert row.profile["salary_matrix"] == [{"category": 2, "remote_after": "0"}]
    evt = m.AuditEvent.objects.filter(operation="vacancy_updated", vacancy_id=pk).latest(
        "created_at"
    )
    assert evt.changes["employment_type"] == {"old": "Офис", "new": "Удалённо"}
    client.force_login(team.analyst.user)
    protected = client.get(f"/api/v1/vacancies/{pk}/").json()["data"]
    assert "salary_matrix" not in str(protected) and "110000" not in str(protected)
    with pytest.raises(RuntimeError), transaction.atomic():
        svc.update_vacancy(hr, pk, {"employment_type": "shift"})
        raise RuntimeError("Откат синтетической операции")
    row.refresh_from_db()
    assert row.employment_type == "remote"
    assert m.AuditEvent.objects.filter(operation="vacancy_updated", vacancy_id=pk).count() == 1
    client.force_login(team.hr.user)
    client.post(url, {"form": "profile"})
    row.refresh_from_db()
    assert row.profile["salary_matrix"] == []
    client.post(url, {"form": "profile"})
    assert m.AuditEvent.objects.filter(operation="vacancy_updated", vacancy_id=pk).count() == 2
    assert m.AuditEvent.objects.filter(vacancy_id=pk, changes={}).exists()


def test_resume_draft_processing_permissions_retry_and_confirm(team, vacancy, monkeypatch):
    """Резюме остаётся личным черновиком до явного подтверждения и прикрепляется ровно один раз."""
    svc = container.recruitment_service()
    worker = container.job_service()
    actor = team.hr.actor
    pk = vacancy["id"]
    doc = svc.upload(actor, pk, None, "resume", BytesIO(b"%PDF-1.4 synthetic"), "test.pdf")
    assert not m.Candidate.objects.exists()
    with pytest.raises(BusinessError):
        svc.download(team.other_hr.actor, doc["id"])
    job = m.Job.objects.get(key="document:" + doc["id"])

    def unavailable(*args):
        """Ошибочный контракт виден пользователю."""
        raise BusinessError("synthetic_contract", "Тестовая ошибка")

    monkeypatch.setattr(worker.documents, "text", unavailable)
    worker.execute(str(job.id))
    assert svc.resume_draft(actor, pk, doc["id"])["job"]["status"] == "failed"
    svc.jobs.action(actor, str(job.id), "retry")
    monkeypatch.setattr(worker.documents, "text", lambda d: "Тестовый текст")
    fields = [
        {"field": key, "value": value, "quote": "Синтетический источник"}
        for key, value in (
            ("full_name", "Тестовый Черновик"),
            ("desired_income", "45000"),
            ("education", "Высшее"),
        )
    ]
    monkeypatch.setattr(worker.documents, "extract", lambda *a: {"fields": fields})
    worker.execute(str(job.id))
    assert svc.resume_draft(actor, pk, doc["id"])["fields"]["full_name"] == "Тестовый Черновик"
    values = {
        "draft_id": doc["id"],
        "submission_id": str(uuid4()),
        "full_name": "Исправленное имя",
        "desired_income": "50000",
        "source": "Авито Работа",
    }
    candidate = svc.create_candidate(actor, pk, values)
    assert svc.create_candidate(actor, pk, values)["id"] == candidate["id"]
    assert m.Candidate.objects.count() == 1 and m.Document.objects.get(
        pk=doc["id"]
    ).candidate_id == UUID(candidate["id"])
    assert (
        candidate["questionnaire"]["desired_income"] == "50000.00"
        and candidate["source"] == "Авито Работа"
    )
    assert candidate["ai_suggestions"]["education"]["value"] == "Высшее"
    assert svc.candidate(actor, candidate["id"])["completeness"] > 0
    denied = type(actor)(actor.id, actor.permissions - {"view_salary"})
    assert "desired_income" not in str(svc.candidate(denied, candidate["id"])["ai_suggestions"])
    with pytest.raises(BusinessError):
        svc.create_candidate(
            denied, pk, {**values, "submission_id": str(uuid4()), "draft_id": None}
        )
    extra = svc.upload(actor, pk, None, "resume", BytesIO(b"%PDF-1.4 draft"), "draft.pdf")
    svc.discard_document(actor, pk, extra["id"], "resume")
    with pytest.raises(BusinessError):
        svc.resume_draft(actor, pk, extra["id"])


def test_recording_and_assignment_files(team, vacancy, monkeypatch):
    """Действительные типы, три файла, дедупликация и проверка вопросов HR."""
    svc = container.recruitment_service()
    worker = container.job_service()
    actor = team.hr.actor
    pk = vacancy["id"]
    with pytest.raises(BusinessError, match="аудио или видео"):
        svc.upload(actor, pk, None, "recording", BytesIO(b"docx"), "interview.docx", "Согласие")
    assert not m.Document.objects.filter(vacancy_id=pk).exists()
    svc.save_question(actor, pk, {"text": "Первый вопрос?"})
    wav = b"RIFF" + bytes(128)
    doc = svc.upload(actor, pk, None, "recording", BytesIO(wav), "test.wav", "Тестовая запись")
    assert (
        svc.upload(actor, pk, None, "recording", BytesIO(wav), "test.wav", "Тестовая запись")["id"]
        == doc["id"]
    )
    monkeypatch.setattr(worker.asr, "transcribe", lambda d: "Первый вопрос? Новый вопрос?")
    monkeypatch.setattr(
        worker.documents,
        "extract",
        lambda *a: {
            "questions": [
                {"text": "  первый вопрос?"},
                {"text": "Новый вопрос?"},
                {"text": "Новый   вопрос?"},
            ]
        },
    )
    job = m.Job.objects.get(key="document:" + doc["id"])
    worker.execute(str(job.id))
    job.refresh_from_db()
    assert job.result["questions_proposed"] == 1
    q = m.Question.objects.get(source_document_id=doc["id"])
    assert not q.confirmed and not q.active
    svc.save_question(
        actor, pk, {"text": "Проверенный вопрос?", "confirmed": True, "active": True}, str(q.id)
    )
    assert m.Question.objects.get(pk=q.id).active
    files = [
        svc.upload(actor, pk, None, "test_task", BytesIO(b"%PDF-" + bytes([i])), f"f{i}.pdf")
        for i in range(3)
    ]
    with pytest.raises(BusinessError, match="трёх"):
        svc.upload(actor, pk, None, "test_task", BytesIO(b"%PDF-4"), "f4.pdf")
    assert (
        svc.upload(actor, pk, None, "test_task", BytesIO(b"%PDF-" + bytes([0])), "repeat.pdf")["id"]
        == files[0]["id"]
    )
    svc.update_vacancy(
        actor,
        pk,
        {
            "test_task": {
                "days": 7,
                "criteria": "Точность",
                "document_ids": [f["id"] for f in files],
            }
        },
    )
    svc.discard_document(actor, pk, files[0]["id"], "test_task")
    assert len(svc.vacancy(actor, pk)["test_task"]["document_ids"]) == 2
    handle, _ = svc.download(actor, files[0]["id"])
    handle.close()


def test_excel_profile_and_inflections(team, vacancy):
    """Заполненный обычный шаблон и оригинал сохраняются вместе с вакансией."""
    book = load_workbook(BytesIO(container.profile_template()))
    sheet = book.active
    sheet.append(
        ["Задачи", "Требования", "Приветствуется", "Условия", "График", "Синтетический город"]
    )
    out = BytesIO()
    book.save(out)
    svc = container.recruitment_service()
    result = svc.create_vacancy(
        team.customer.actor,
        {
            "unit_id": vacancy["unit_id"],
            "title": "Excel",
            "_profile_file": SimpleUploadedFile("profile.xlsx", out.getvalue()),
        },
    )
    assert (
        result["profile"]["location"] == "Синтетический город"
        and svc.repository.vacancy_documents(result["id"])[0]["kind"] == "profile"
    )
    assert [counted(i, "день,дня,дней") for i in (0, 1, 2, 5, 11, 12, 13, 14, 21, 22)] == [
        "0 дней",
        "1 день",
        "2 дня",
        "5 дней",
        "11 дней",
        "12 дней",
        "13 дней",
        "14 дней",
        "21 день",
        "22 дня",
    ]
