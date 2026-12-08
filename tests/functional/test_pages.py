# tests/functional/test_pages.py
"""Проверка реального SSR всех разделов и вкладок с синтетическими данными."""

from django.test import Client
from pydantic import SecretStr

from application.integration_schema import SCHEMAS
from core import container
from persistence_app.models import Integration


def test_pages_and_tabs_render(team, approved_candidate):
    """Каждая доступная кнопкам страница действительно рендерится, включая форму интеграций."""
    for slug, schema in SCHEMAS.items():
        config = {
            key: value
            for key, value in schema().model_dump().items()
            if not isinstance(value, SecretStr)
        }
        Integration.objects.create(
            slug=slug, config=config, ciphertext=container.cipher().encrypt({})
        )
    client = Client()
    client.force_login(team.admin.user)
    urls = [
        "/",
        "/vacancies/new/",
        "/tasks/",
        "/hires/",
        "/reserve/",
        "/integrations/",
        "/analytics/",
        "/admin/",
    ]
    urls += [
        f"/vacancies/{approved_candidate['vacancy_id']}/?tab={tab}"
        for tab in ("profile", "candidates", "questions", "test", "route", "it", "history")
    ]
    urls += [
        f"/candidates/{approved_candidate['id']}/?tab={tab}"
        for tab in ("questionnaire", "interview", "skills", "opinions", "approval", "test", "offer")
    ]
    urls += [
        "/directories/?kind=" + kind
        for kind in (
            "units",
            "positions",
            "employees",
            "salary",
            "routes",
            "checklists",
            "offer_templates",
        )
    ]
    for url in urls:
        response = client.get(url)
        assert response.status_code == 200, (url, response.content[:500])
    assert b'name="password"' not in client.get("/api/v1/integrations/").content


def test_html_creates_real_vacancy_and_question(team):
    """Обычная HTML-форма записывает заявку и редактирует вопрос через тот же use-case API."""
    from persistence_app.models import Employee, Question, Unit, Vacancy

    unit = Unit.objects.create(name="Тестовый отдел HTML", external_key="synthetic-html-unit")
    client = Client()
    client.force_login(team.admin.user)
    response = client.post(
        "/actions/vacancy/create/",
        {
            "form": "vacancy",
            "unit_id": str(unit.id),
            "title": "HTML инженер",
            "customer_employee_id": str(
                Employee.objects.create(
                    external_key="test-html", full_name="Заказчик HTML", unit=unit
                ).pk
            ),
            "headcount": 1,
            "employment_type": "office",
        },
    )
    assert response.status_code == 302
    vacancy = Vacancy.objects.get(title="HTML инженер")
    response = client.post(
        f"/actions/vacancy/{vacancy.id}/question/",
        {
            "form": "question",
            "text": "Синтетический вопрос",
            "group": "values",
            "order": 0,
            "active": "on",
            "confirmed": "on",
        },
    )
    question = Question.objects.get(vacancy=vacancy)
    client.post(
        f"/actions/vacancy/{vacancy.id}/question/",
        {
            "form": "question",
            "question_id": str(question.id),
            "text": "Изменённый вопрос",
            "group": "values",
            "order": 1,
            "active": "on",
            "confirmed": "on",
        },
    )
    question.refresh_from_db()
    assert Question.objects.count() == 1 and question.text == "Изменённый вопрос"
