# tests/frontend/test_acceptance_browser.py
"""Браузерная приёмка изменённых экранов на отдельной базе с синтетическими людьми."""

from io import BytesIO
from pathlib import Path

import pytest
from playwright.sync_api import expect

from core import container
from persistence_app.models import Job
from tests.frontend.test_browser import browser_page, login, prepared_browser_data

__all__ = ["browser_page", "prepared_browser_data"]
pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]


def test_acceptance_screens_and_posted_values(browser_page, vacancy, team):
    """Проверяет реальные POST, повторное открытие и делает снимки для реестра замечаний."""
    page, base = browser_page
    folder = Path(".tmp/browser/after")
    folder.mkdir(parents=True, exist_ok=True)

    def capture(name):
        """Сохраняет только экран синтетической базы."""
        page.screenshot(path=str(folder / (name + ".png")), full_page=True)

    login(page, base, team.admin.user.username)
    page.goto(base + "/vacancies/new/")
    page.locator("[name=position_id]").select_option(vacancy["position_id"])
    expect(page.locator("[data-preview=duties]")).to_have_text("Тестовые обязанности")
    for key in ("requirements", "welcome", "terms"):
        expect(page.locator(f"[data-preview={key}]")).not_to_have_text("Не заполнено")
    page.locator("[name=customer_employee_id]").select_option(str(team.customer.user.employee_id))
    page.get_by_label("Формат занятости").select_option("remote")
    capture("01-03-new-request")
    page.get_by_role("button", name="Создать заявку").click()
    pk = page.url.split("/vacancies/")[1].split("/")[0]
    expect(
        page.get_by_text(team.customer.user.employee.full_name, exact=True).first
    ).to_be_visible()
    page.goto(base + "/?mode=action")
    card = page.locator("[data-vacancy-card]").filter(
        has=page.locator(f'a[href="/vacancies/{pk}/"]')
    )
    capture("10-board-claim")
    card.get_by_role("button", name="Взять в подбор").click()
    page.goto(base + f"/vacancies/{pk}/")
    expect(page.get_by_role("link", name="Кандидаты (0)")).to_have_attribute("aria-current", "page")
    expect(page.get_by_text("Кандидатов пока нет.", exact=False)).to_be_visible()
    capture("07-08-09-22-vacancy")
    page.get_by_role("link", name="+ Добавить кандидата", exact=True).click()
    page.get_by_label("ФИО").fill("Синтетический Кандидат Приёмки")
    page.get_by_label("Источник").select_option("Авито Работа")
    page.get_by_label("Ожидания по доходу", exact=False).fill("45000")
    capture("04-05-candidate")
    page.get_by_role("button", name="Добавить", exact=True).click()
    expect(page.get_by_role("heading", name="Синтетический Кандидат Приёмки")).to_be_visible()
    expect(page.get_by_text("Источник: Авито Работа", exact=False)).to_be_visible()
    page.goto(base + f"/vacancies/{pk}/?tab=profile")
    page.locator("summary").filter(has_text="Параметры трудоустройства").click()
    expect(page.locator("dd").filter(has_text="Удалённо").first).to_be_visible()
    capture("06-format")
    page.get_by_role("link", name="Редактировать", exact=True).click()
    field = page.locator('[name="salary_3_remote_after"]')
    field.fill("71000")
    page.locator('[name="employment_type"]').select_option("office")
    page.get_by_role("button", name="Сохранить профиль").click()
    expect(field).to_have_value("71000")
    capture("23-salary-matrix")
    page.get_by_role("link", name="История", exact=True).click()
    expect(page.get_by_text("Удалённо → Офис", exact=False).first).to_be_visible()
    capture("24-history")
    page.get_by_role("link", name="Настройка", exact=True).click()
    expect(page.get_by_text("Согласуют по порядку")).to_be_visible()
    capture("11-12-route")
    page.get_by_role("link", name="Шаблон заявки в IT", exact=True).click()
    group = page.locator("fieldset").filter(
        has=page.get_by_role("button", name="Добавить · ПО", exact=True)
    )
    group.locator("button[data-add-item]").click()
    group.locator("input").fill("Тестовый редактор")
    page.get_by_role("button", name="Сохранить шаблон IT-заявки").click()
    expect(group.locator("input")).to_have_value("Тестовый редактор")
    capture("13-it")
    page.get_by_role("link", name="Вопросы к собеседованию", exact=True).click()
    page.locator("input[data-recording]").set_input_files(
        {"name": "transcript.docx", "mimeType": "application/octet-stream", "buffer": b"synthetic"}
    )
    expect(page.get_by_role("alert").filter(has_text="аудио или видео")).to_be_visible()
    capture("14-15-recording")
    page.get_by_role("link", name="Тестовое задание", exact=True).click()
    expect(page.get_by_text("Срок не задан")).to_be_visible()
    page.get_by_label("Критерии оценки").fill("Тестовая оценка")
    page.get_by_role("button", name="Сохранить задание").click()
    expect(page.get_by_text("Срок выполнения: 7 дней")).to_be_visible()
    capture("16-17-test")
    page.goto(base + "/directories/")
    page.get_by_role("searchbox").fill("Синтетический инженер")
    page.get_by_role("button", name="Найти").click()
    expect(page.get_by_role("cell", name="Синтетический инженер", exact=False)).to_be_visible()
    capture("18-directories")
    page.goto(base + "/directories/?kind=units")
    expect(page.get_by_text("Нет · верхний уровень", exact=True)).to_be_visible()
    capture("19-units")
    page.goto(base + f"/vacancies/{pk}/")
    page.locator("[data-toggle-hints]").click()
    page.reload()
    expect(page.locator("[data-toggle-hints]")).to_have_attribute("aria-pressed", "false")
    expect(page.locator("[data-hint]")).to_be_hidden()
    page.set_viewport_size({"width": 390, "height": 844})
    capture("25-mobile")


@pytest.fixture
def processed_materials(team, vacancy, monkeypatch):
    """Сохраняет результаты настоящего worker с детерминированными ответами тестовых адаптеров."""
    actor = team.admin.actor
    svc = container.recruitment_service()
    worker = container.job_service()
    resume = svc.upload(
        actor, vacancy["id"], None, "resume", BytesIO(b"%PDF-1.4 test"), "synthetic-resume.pdf"
    )
    record = svc.upload(
        actor,
        vacancy["id"],
        None,
        "recording",
        BytesIO(b"RIFF" + bytes(64)),
        "synthetic-interview.wav",
        "Искусственная тестовая беседа",
    )
    monkeypatch.setattr(worker.documents, "text", lambda d: "Синтетическое резюме")
    monkeypatch.setattr(
        worker.asr, "transcribe", lambda d: "Как проверить изделие? Чем измерить диаметр?"
    )
    monkeypatch.setattr(
        worker.documents,
        "extract",
        lambda text, kind: (
            {
                "fields": [
                    {
                        "field": "full_name",
                        "value": "Синтетическая Анкета",
                        "quote": "Синтетическая Анкета",
                    }
                ]
            }
            if kind == "resume"
            else {
                "questions": [{"text": "Как проверить изделие?"}, {"text": "Чем измерить диаметр?"}]
            }
        ),
    )
    for doc in (resume, record):
        job = Job.objects.get(key="document:" + doc["id"])
        worker.execute(str(job.id))
        job.refresh_from_db()
        assert job.status == "succeeded"
    return resume["id"]


def test_review_ai_materials(processed_materials, browser_page, team, vacancy):
    """HR принимает исправленную карточку и отклоняет либо подтверждает разные вопросы."""
    page, base = browser_page
    login(page, base, team.admin.user.username)
    url = base + "/vacancies/" + vacancy["id"] + "/"
    page.goto(url + "?tab=candidates&edit=candidate&draft=" + processed_materials)
    expect(page.locator('input[name="full_name"]')).to_have_value("Синтетическая Анкета")
    page.locator('input[name="full_name"]').fill("Синтетическая Анкета Проверена")
    folder = Path(".tmp/browser/after")
    folder.mkdir(parents=True, exist_ok=True)
    page.locator("#candidate-editor").screenshot(path=str(folder / "04-resume-review.png"))
    page.get_by_role("button", name="Добавить", exact=True).click()
    expect(page.get_by_role("heading", name="Синтетическая Анкета Проверена")).to_be_visible()
    page.goto(url + "?tab=questions")
    expect(page.get_by_text("Расшифровка готова. Новых вопросов: 2.")).to_be_visible()
    page.screenshot(path=str(folder / "15-recording-reviewed.png"), full_page=True)
    question = page.locator("details").filter(
        has=page.locator("summary").filter(has_text="Как проверить изделие?")
    )
    question.get_by_role("button", name="Принять вопрос").click()
    other = page.locator("details").filter(
        has=page.locator("summary").filter(has_text="Чем измерить диаметр?")
    )
    other.get_by_role("button", name="Отклонить предложение").click()
    page.reload()
    expect(page.get_by_role("button", name="Принять вопрос")).to_have_count(0)
    expect(page.locator("summary").filter(has_text="Чем измерить диаметр?")).to_contain_text(
        "Выключен"
    )
