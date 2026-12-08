# tests/conftest.py
"""Синтетические пользователи, справочники и подмены внешних эффектов без реальных credentials."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone

from accounts_app.models import User
from core import container
from domain.common import Actor
from persistence_app.models import Employee, Position, Unit
from repositories.directory import bootstrap_roles


@pytest.fixture(autouse=True)
def isolated_configuration(settings, monkeypatch, tmp_path):
    """Изолирует файловое хранилище и инфраструктурный cache каждого теста."""
    monkeypatch.setenv("APP_ENV", "testing")
    settings.MEDIA_ROOT = tmp_path / "media"
    monkeypatch.setenv("MEDIA_ROOT", str(settings.MEDIA_ROOT))
    container.configuration.cache_clear()
    yield
    container.configuration.cache_clear()


@pytest.fixture
def team(db):
    """Создаёт независимые роли, не требуя SMTP, RabbitMQ или реального сервера."""
    bootstrap_roles()
    result = {}
    for name, role in (
        ("hr", "HR"),
        ("other_hr", "HR"),
        ("customer", "Заказчик вакансии"),
        ("manager", "Руководитель отдела"),
        ("director", "Генеральный директор"),
        ("economist", "Экономист"),
        ("executive", "Исполнительный директор"),
        ("it", "IT-специалист"),
        ("personnel", "Менеджер по кадровому делу"),
        ("analyst", "Бизнес-аналитик"),
    ):
        user = User.objects.create_user(
            username="synthetic_" + name,
            password="Synthetic-test-pass-482!",
            email=name + "@example.invalid",
        )
        user.groups.add(Group.objects.get(name=role))
        permissions = frozenset(
            permission.split(".")[-1]
            for permission in user.get_all_permissions()
            if permission.startswith("accounts_app.")
        )
        result[name] = SimpleNamespace(user=user, actor=Actor(str(user.id), permissions))
    admin = User.objects.create_superuser(
        username="synthetic_admin",
        password="Synthetic-test-pass-482!",
        email="admin@example.invalid",
    )
    result["admin"] = SimpleNamespace(user=admin, actor=Actor(str(admin.id), admin=True))
    return SimpleNamespace(**result)


@pytest.fixture
def vacancy(team):
    """Создаёт синтетическую вакансию с полным маршрутом и матрицей оплаты."""
    unit = Unit.objects.create(name="Синтетическое подразделение", external_key="synthetic-unit")
    route = [
        {
            "title": "HR-собеседование",
            "assignee_id": team.hr.actor.id,
            "kind": "interview",
            "role": "hr",
            "required": True,
        },
        {
            "title": "Решение руководителя",
            "assignee_id": team.manager.actor.id,
            "kind": "approval",
            "role": "manager",
            "required": True,
        },
        {
            "title": "Финальное утверждение ГД",
            "assignee_id": team.director.actor.id,
            "kind": "approval",
            "role": "director",
            "required": True,
        },
    ]
    position = Position.objects.create(
        name="Синтетический инженер",
        external_key="synthetic-position",
        unit=unit,
        profile={
            "duties": "Тестовые обязанности",
            "requirements": "Чтение технического задания",
            "welcome": "Опыт проверки чертежей",
            "terms": "Обучение под руководством наставника",
            "soft_skills": ["Работа в команде"],
            "questions": [{"text": "Какие инструменты вы используете?"}],
            "skills": ["Чтение чертежей"],
            "salary_matrix": [
                {
                    "category": 1,
                    "onsite_probation": "100000.00",
                    "onsite_after": "110000.00",
                    "remote_probation": "90000.00",
                    "remote_after": "99000.00",
                }
            ],
        },
        route=route,
    )
    for user in (team.customer.user, team.admin.user):
        user.employee = Employee.objects.create(
            external_key="test:" + user.username,
            full_name="Заказчик " + user.username,
            unit=unit,
            position=position,
        )
        user.save(update_fields=["employee"])
    service = container.recruitment_service()
    result = service.create_vacancy(
        team.customer.actor,
        {"unit_id": str(unit.id), "position_id": str(position.id), "headcount": 2},
    )
    service.claim(team.hr.actor, result["id"])
    return service.vacancy(team.hr.actor, result["id"])


@pytest.fixture
def candidate(team, vacancy):
    """Создаёт проверенную анкету с завершённым HR-интервью и обязательным мнением."""
    from domain.recruitment import QUESTIONNAIRE_FIELDS

    service = container.recruitment_service()
    result = service.create_candidate(
        team.hr.actor,
        vacancy["id"],
        {"full_name": "Синтетический Кандидат", "email": "candidate@example.invalid"},
    )
    service.update_candidate(
        team.hr.actor,
        result["id"],
        {
            "questionnaire": {
                key: "нет" for key in QUESTIONNAIRE_FIELDS if key not in ("full_name", "email")
            }
            | {"full_name": "Синтетический Кандидат", "email": "candidate@example.invalid"}
        },
    )
    now = timezone.now()
    interview = service.schedule_interview(
        team.hr.actor,
        result["id"],
        {
            "interviewer_id": team.hr.actor.id,
            "starts_at": (now + timedelta(days=2)).isoformat(),
            "ends_at": (now + timedelta(days=2, hours=1)).isoformat(),
        },
    )
    service.complete_interview(
        team.hr.actor,
        result["id"],
        interview["id"],
        {"answers": {}, "scores": {"Чтение чертежей": 4}},
    )
    service.opinion(
        team.hr.actor,
        result["id"],
        {"decision": "recommend", "comment": "Синтетическое мнение по документированным ответам"},
    )
    return service.candidate(team.hr.actor, result["id"])


@pytest.fixture
def approved_candidate(team, candidate):
    """Проводит реальные application-переходы до черновика оффера без внешних интеграций."""
    service = container.workflow_service()
    approval = service.submit(team.hr.actor, candidate["id"], "candidate", {})
    service.decide(
        team.manager.actor,
        approval["id"],
        approval["steps"][0]["id"],
        "approved",
        "Проверено руководителем",
    )
    service.decide(
        team.director.actor, approval["id"], approval["steps"][1]["id"], "approved", "Утверждено ГД"
    )
    return candidate
