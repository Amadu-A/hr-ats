# tests/functional/test_security.py
"""Серверные границы доступа, конфиденциальность настроек и защита приватных документов."""

from io import BytesIO
from urllib.parse import parse_qs, urlsplit

import pytest
from django.test import Client

from core import container
from domain.common import BusinessError
from infrastructure.crypto import FernetCipher
from infrastructure.email import SMTPAdapter
from infrastructure.oauth import OAuthClient
from persistence_app.models import Integration, Job
from repositories.integrations import DjangoIntegrationRepository


def test_anonymous_and_analyst_permissions(team, candidate):
    """Без сессии API закрыт; аналитик не читает анкеты и финансовые данные."""
    client = Client()
    assert client.get("/api/v1/vacancies/").status_code == 403
    client.force_login(team.analyst.user)
    assert client.get(f"/api/v1/candidates/{candidate['id']}/").status_code == 403
    result = client.get(f"/api/v1/vacancies/{candidate['vacancy_id']}/").json()["data"]
    assert "salary_matrix" not in result["profile"]
    assert result["candidates"] == []


def test_assigned_candidate_does_not_open_other_candidates(team, vacancy, candidate):
    """Назначение на одно согласование не открывает остальные анкеты той же вакансии."""
    container.workflow_service().submit(team.hr.actor, candidate["id"], "candidate", {})
    other = container.recruitment_service().create_candidate(
        team.hr.actor, vacancy["id"], {"full_name": "Другой синтетический кандидат"}
    )
    client = Client()
    client.force_login(team.manager.user)
    assert client.get(f"/api/v1/candidates/{candidate['id']}/").status_code == 200
    assert client.get(f"/api/v1/candidates/{other['id']}/").status_code == 404
    assert (
        "desired_income"
        not in client.get(f"/api/v1/candidates/{candidate['id']}/").json()["data"]["questionnaire"]
    )


def test_private_download_checks_candidate_scope(team, candidate):
    """Знание UUID файла не позволяет постороннему пользователю скачать оригинал."""
    content = container.renderer().render(
        "Синтетическое резюме", [("ФИО", "Тестовый Кандидат")], "pdf"
    )
    document = container.recruitment_service().upload(
        team.hr.actor,
        candidate["vacancy_id"],
        candidate["id"],
        "resume",
        BytesIO(content),
        "resume.pdf",
    )
    client = Client()
    client.force_login(team.manager.user)
    assert client.get(f"/documents/{document['id']}/").status_code in (403, 404)
    client.force_login(team.hr.user)
    assert client.get(f"/documents/{document['id']}/").status_code == 200


def test_cipher_and_masked_settings_are_not_restored(team, monkeypatch):
    """Bootstrap не возвращает намеренно очищенный секрет; HTML/JSON не содержат ciphertext или пароль."""
    key = "c3ludGhldGljLXRlc3RzLWtleS0wMDAwMDAwMDAwMDA="
    cipher, repository = FernetCipher(key), DjangoIntegrationRepository()
    repository.initialize(
        "smtp",
        {
            "enabled": True,
            "host": "smtp.mail.ru",
            "port": 465,
            "username": "synthetic@example.invalid",
            "from_address": "synthetic@example.invalid",
            "from_name": "Тест",
            "encryption": "ssl",
            "timeout_seconds": 30,
            "notifications_enabled": True,
            "email_notifications_enabled": True,
            "test_mode": True,
            "test_recipient": "test@example.invalid",
        },
        cipher.encrypt({"password": "synthetic-smtp-password"}),
    )
    service = container.integration_service()
    public = service.public(team.admin.actor, "smtp")
    assert "synthetic-smtp-password" not in str(public)
    assert "ciphertext" not in str(public)
    assert "synthetic-smtp-password" not in Integration.objects.get(slug="smtp").ciphertext
    service.save(team.admin.actor, "smtp", {"password": ""})
    assert service.runtime("smtp")[1]["password"] == "synthetic-smtp-password"
    service.save(team.admin.actor, "smtp", {}, clear=["password"])
    assert "password" not in service.runtime("smtp")[1]
    repository.initialize("smtp", {"enabled": True}, cipher.encrypt({"password": "old-seed-value"}))
    assert "password" not in service.runtime("smtp")[1]


def test_settings_cannot_redirect_credentials(team):
    """Администраторская форма не расширяет операторский allowlist внешних endpoints."""
    Integration.objects.create(
        slug="smtp", config={"enabled": False}, ciphertext=container.cipher().encrypt({})
    )
    with pytest.raises(BusinessError) as error:
        container.integration_service().save(
            team.admin.actor, "smtp", {"host": "169.254.169.254", "password": "synthetic-value"}
        )
    assert error.value.code == "host_forbidden"


def test_smtp_test_mode_replaces_all_recipients(monkeypatch):
    """SMTP получает только тестовый адрес; реальный кандидат, CC и BCC отсутствуют."""
    seen = {}

    class Connection:
        """Контролируемый SMTP transport, не устанавливающий сетевое соединение."""

        def __enter__(self):
            """Возвращает тестовый контекст соединения."""
            return self

        def __exit__(self, *args):
            """Не подавляет исключения проверяемой операции."""
            return False

        def send_message(self, message, **kwargs):
            """Сохраняет envelope и заголовки для проверки тестового режима."""
            seen.update(message=message, **kwargs)
            return {}

    adapter = SMTPAdapter(container.network_policy())
    monkeypatch.setattr(adapter, "_connect", lambda *args: Connection())
    adapter.send(
        {
            "test_mode": True,
            "test_recipient": "safe-test@example.invalid",
            "from_name": "Тест",
            "from_address": "sender@example.invalid",
        },
        {},
        {
            "id": "synthetic-id",
            "recipient": "real-candidate@example.invalid",
            "subject": "Тест",
            "body": "Синтетические данные",
        },
        [],
    )
    assert seen["to_addrs"] == ["safe-test@example.invalid"]
    assert seen["message"]["To"] == "safe-test@example.invalid"
    assert not seen["message"]["Cc"] and not seen["message"]["Bcc"]
    assert "real-candidate" not in seen["message"].as_string()


def test_oauth_state_and_csrf_are_required(team):
    """OAuth callback без одноразового state не обменивает код, а POST без CSRF запрещён."""
    client = Client(enforce_csrf_checks=True)
    client.force_login(team.admin.user)
    assert client.post("/actions/integration/smtp/check/", {}).status_code == 403
    assert client.post("/oauth/hh/").status_code == 403
    response = client.get("/oauth/hh/?code=synthetic-code&state=wrong")
    assert response.status_code == 302
    assert not Job.objects.exists()


def test_oauth_start_and_single_use_callback(team, client, monkeypatch):
    """Запуск требует прав, а код обменивается один раз в исходной сессии до истечения TTL."""
    path = "/oauth/hh/"
    Integration.objects.create(
        slug="hh",
        config={"client_id": "test-client", "redirect_uri": "https://ats.example.invalid" + path},
        ciphertext=container.cipher().encrypt({"client_secret": "synthetic-oauth-secret"}),
    )
    client.force_login(team.hr.user)
    assert client.post(path).status_code == 403
    assert "oauth:hh" not in client.session
    client.force_login(team.admin.user)
    response = client.post(path)
    assert "Location" not in response and "no-store" in response["Cache-Control"]
    url = response.json()["data"]["authorization_url"]
    state = parse_qs(urlsplit(url).query)["state"][0]
    assert state == client.session["oauth:hh"]["state"]
    calls = []

    def exchange(self, slug, config, secrets, code):
        """Регистрирует только дошедшие до обмена синтетические коды."""
        calls.append(code)
        return {"access_token": "synthetic-access-token"}

    monkeypatch.setattr(OAuthClient, "exchange", exchange)
    other = Client()
    other.force_login(team.admin.user)
    other.get(path, {"state": state, "code": "other-session"})
    client.get(path, {"state": state, "code": "first"})
    client.get(path, {"state": state, "code": "replay"})
    client.post(path)
    session = client.session
    session["oauth:hh"]["expires"] = 0
    session.save()
    client.get(path, {"state": session["oauth:hh"]["state"], "code": "expired"})
    assert calls == ["first"]
