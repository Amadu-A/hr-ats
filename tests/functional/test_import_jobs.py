# tests/functional/test_import_jobs.py
"""Идемпотентный импорт, повторная доставка и сохранение ручных значений анкеты."""

from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace

import pytest
from django.utils import timezone

from core import container
from domain.common import BusinessError
from persistence_app.models import Candidate, Employee, Job, Position, Unit


def test_organization_preview_repeat_and_manual_conflict(team):
    """Preview не пишет БД; повтор не дублирует записи и не затирает ручную правку."""
    rows = [
        {
            "kind": "units",
            "values": {"external_key": "synthetic-root", "name": "Синтетическая компания"},
        },
        {
            "kind": "units",
            "values": {
                "external_key": "synthetic-child",
                "parent_key": "synthetic-root",
                "name": "Синтетический отдел",
            },
        },
        {
            "kind": "positions",
            "values": {
                "external_key": "synthetic-pos",
                "unit_key": "synthetic-child",
                "name": "Инженер",
            },
        },
        {
            "kind": "employees",
            "values": {
                "external_key": "synthetic-person",
                "unit_key": "synthetic-child",
                "position_key": "synthetic-pos",
                "full_name": "Синтетический Сотрудник",
            },
        },
    ]
    service = container.directory_service()
    preview = service.import_rows(team.admin.actor, rows)
    assert preview["created"] == 4 and Unit.objects.count() == 0
    applied = service.import_rows(team.admin.actor, rows, apply=True)
    assert applied["created"] == 4
    repeated = service.import_rows(team.admin.actor, rows, apply=True)
    assert repeated["created"] == 0 and repeated["skipped"] == 4
    unit = Unit.objects.get(external_key="synthetic-child")
    assert unit.parent.external_key == "synthetic-root"
    Employee.objects.filter(external_key="synthetic-person").update(full_name="Ручная правка HR")
    conflict = service.import_rows(team.admin.actor, rows, apply=True)
    assert len(conflict["conflicts"]) == 1
    assert Employee.objects.get(external_key="synthetic-person").full_name == "Ручная правка HR"
    assert Employee.objects.count() == Position.objects.count() == 1


def test_job_claim_prevents_duplicate_delivery(team):
    """Два consumer не исполняют одно queued задание одновременно."""
    repository = container.notification_service().jobs
    job = repository.enqueue(
        "extract", {"document_id": "synthetic"}, "synthetic-key", team.hr.actor.id
    )
    assert repository.claim(job["id"], 900, 3)["attempts"] == 1
    assert repository.claim(job["id"], 900, 3) is None
    repository.finish(job["id"], "succeeded")
    assert repository.claim(job["id"], 900, 3) is None


def test_expired_job_is_recoverable_and_attempts_bounded(team):
    """Потерянный worker восстанавливается по lease, но не создаёт бесконечный retry."""
    repository = container.notification_service().jobs
    job = repository.enqueue("extract", {}, "synthetic-expired", team.hr.actor.id)
    repository.claim(job["id"], 60, 1)
    Job.objects.filter(pk=job["id"]).update(lease_until=timezone.now() - timedelta(seconds=1))
    assert repository.claim(job["id"], 60, 1) is None
    assert Job.objects.get(pk=job["id"]).status == "failed"


def test_ai_extraction_does_not_replace_confirmed_fields(team, candidate, monkeypatch):
    """Результат модели остаётся предложением и не меняет проверенные контакты или решение."""
    content = container.renderer().render(
        "Синтетическое резюме", [("Образование", "Синтетическое образование")], "pdf"
    )
    document = container.recruitment_service().upload(
        team.hr.actor,
        candidate["vacancy_id"],
        candidate["id"],
        "resume",
        BytesIO(content),
        "resume.pdf",
    )
    service = container.job_service()
    monkeypatch.setattr(service.documents, "text", lambda _: "Синтетический текст")
    monkeypatch.setattr(
        service.documents,
        "extract",
        lambda *args: {
            "fields": [
                {"field": "email", "value": "wrong@example.invalid", "quote": "Синтетический текст"}
            ]
        },
    )
    job = Job.objects.get(key="document:" + document["id"])
    service.execute(str(job.id))
    stored = Candidate.objects.get(pk=candidate["id"])
    assert stored.email == "candidate@example.invalid"
    assert "email" not in stored.ai_suggestions
    assert stored.status == "interview"


def test_corrupt_pdf_is_a_diagnosable_error(team):
    """Повреждённый PDF не выдаётся за успешное извлечение."""
    saved = container.storage().save(BytesIO(b"%PDF-invalid"), "broken.pdf", {".pdf"})
    processor = container.job_service().documents
    with pytest.raises(BusinessError) as error:
        processor.text({**saved, "kind": "resume"})
    assert error.value.code == "document_corrupt"


def test_import_cannot_replace_record_by_internal_id(team, vacancy):
    """Внешний файл не может обойти подтверждение перезаписи подстановкой внутреннего UUID."""
    rows = [
        {
            "kind": "units",
            "values": {
                "external_key": "synthetic-other-key",
                "id": vacancy["unit_id"],
                "name": "Скрытая подмена",
            },
        }
    ]
    with pytest.raises(BusinessError) as error:
        container.directory_service().import_rows(team.admin.actor, rows, apply=True)
    assert error.value.code == "import_fields"
    assert Unit.objects.get(pk=vacancy["unit_id"]).name == "Синтетическое подразделение"


def test_russian_scan_uses_configured_cpu_ocr_and_keeps_original(team, monkeypatch):
    """Скан отправляется существующему CPU OCR с ISO-языками; исходный файл не меняется."""
    from PIL import Image
    from pypdf import PdfReader

    stream = BytesIO()
    Image.new("RGB", (300, 200), "white").save(stream, format="PDF")
    content = stream.getvalue()
    assert not PdfReader(BytesIO(content)).pages[0].extract_text()
    saved = container.storage().save(BytesIO(content), "scan.pdf", {".pdf"})
    processor = container.job_service().documents
    monkeypatch.setattr(
        processor.integrations,
        "runtime",
        lambda slug: ({"enabled": True}, {"api_key": "synthetic-key"}),
    )
    requests = []

    def converted(method, url, **kwargs):
        """Проверяет документированный контракт без внешнего запроса в CI."""
        requests.append(kwargs["data"])
        return SimpleNamespace(
            json=lambda: {"document": {"md_content": "Образование: высшее техническое."}}
        )

    monkeypatch.setattr(processor.http, "request", converted)
    text = processor.text({**saved, "kind": "resume"})
    assert "Образование" in text
    assert requests[0]["ocr_preset"] == "tesseract"
    assert requests[0]["ocr_lang"] == ["iso:ru", "iso:en"]
    with container.storage().open(saved["path"]) as original:
        assert original.read() == content


def test_ocr_missing_result_is_diagnosable(team, monkeypatch):
    """Docling 404 при отсутствующем OCR-результате не выдаётся за успешный разбор документа."""
    processor = container.job_service().documents
    monkeypatch.setattr(
        processor.integrations,
        "runtime",
        lambda slug: ({"enabled": True}, {"api_key": "synthetic-key"}),
    )

    def failed(*args, **kwargs):
        """Воспроизводит ответ живого стенда при отсутствии OCR-весов."""
        raise BusinessError("external_http_404", "Synthetic result missing", 502)

    monkeypatch.setattr(processor.http, "request", failed)
    with pytest.raises(BusinessError) as error:
        processor._ocr(b"synthetic", "scan.pdf")
    assert error.value.code == "docling_ocr_unavailable"
