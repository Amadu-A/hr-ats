# tests/frontend/test_browser.py
"""Playwright проверяет формы, фильтры, собственное решение и мобильное отображение без внешних API."""

import os
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright
from pydantic import SecretStr

from application.integration_schema import SCHEMAS
from core import container
from persistence_app.models import Integration

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]


@pytest.fixture
def prepared_browser_data(team, candidate):
    """Готовит ORM до запуска внутреннего event loop синхронного Playwright."""
    approval = container.workflow_service().submit(team.hr.actor, candidate["id"], "candidate", {})
    container.workflow_service().decide(
        team.manager.actor,
        approval["id"],
        approval["steps"][0]["id"],
        "approved",
        "Руководитель проверил",
    )
    for slug, schema in SCHEMAS.items():
        config = {
            key: value
            for key, value in schema().model_dump().items()
            if not isinstance(value, SecretStr)
        }
        Integration.objects.create(
            slug=slug, config=config, ciphertext=container.cipher().encrypt({})
        )


@pytest.fixture
def browser_page(live_server, prepared_browser_data, request):
    """Запускает локальный Chromium; временные результаты остаются в .tmp/browser."""
    if os.environ.get("RUN_E2E") != "true":
        pytest.skip("Включается Linux-командой bash scripts/test.sh")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel=os.environ.get("ATS_TEST_BROWSER", "chromium"),
            headless=True,
            args=["--no-sandbox"],
        )
        context = browser.new_context(
            viewport={"width": 1440, "height": 1000}, locale="ru-RU", timezone_id="Europe/Moscow"
        )
        page = context.new_page()
        yield page, live_server.url
        page.screenshot(path=".tmp/browser/last-" + request.node.name + ".png", full_page=True)
        context.close()
        browser.close()


def login(page, base, username):
    """Входит штатной HTML-формой, не подставляя session cookie напрямую."""
    page.goto(base + "/login/")
    page.get_by_label("Имя пользователя").fill(username)
    page.get_by_label("Пароль").fill("Synthetic-test-pass-482!")
    page.get_by_role("button", name="Войти", exact=True).click()
    page.wait_for_load_state("load")
    expect(page.get_by_role("heading", name="Подбор персонала")).to_be_visible()


def test_board_search_and_real_html_creation(browser_page, team, vacancy):
    """Создаёт заявку и кандидата через UI; фильтр не подменяет данные демонстрационными."""
    page, base = browser_page
    login(page, base, team.admin.user.username)
    page.locator("[data-board-search]").fill("нет такой должности")
    expect(page.locator("[data-vacancy-card]:visible")).to_have_count(0)
    page.locator("[data-board-search]").fill("")
    expect(page.locator("[data-vacancy-card]:visible")).to_have_count(1)
    page.screenshot(path=".tmp/browser/board.png", full_page=True)
    page.get_by_role("link", name="＋ Новая заявка").click()
    page.get_by_label("Новая должность", exact=False).fill("Браузерная синтетическая должность")
    page.get_by_role("button", name="Создать заявку", exact=True).click()
    expect(
        page.get_by_role("heading", name="Браузерная синтетическая должность", exact=True)
    ).to_be_visible()
    page.get_by_role("button", name="Взять в подбор", exact=True).click()
    expect(page.get_by_role("link", name="Кандидаты (0)", exact=True)).to_have_attribute(
        "aria-current", "page"
    )
    page.get_by_text("＋ Добавить кандидата", exact=True).click()
    page.get_by_label("ФИО").fill("Браузерный Тестовый Кандидат")
    page.get_by_label("Email").fill("browser@example.invalid")
    page.get_by_role("button", name="Добавить", exact=True).click()
    expect(
        page.get_by_role("heading", name="Браузерный Тестовый Кандидат", exact=True)
    ).to_be_visible()
    page.get_by_label("Образование").fill("Синтетическое высшее образование")
    page.get_by_role("button", name="Сохранить проверенную анкету").click()
    expect(page.get_by_label("Образование")).to_have_value("Синтетическое высшее образование")
    page.screenshot(path=".tmp/browser/candidate.png", full_page=True)
    page.set_viewport_size({"width": 390, "height": 844})
    expect(
        page.get_by_role("heading", name="Браузерный Тестовый Кандидат", exact=True)
    ).to_be_visible()
    page.screenshot(path=".tmp/browser/mobile-candidate.png", full_page=True)


def test_assigned_director_decision_and_settings(browser_page, team, candidate):
    """ГД принимает своё решение через UI; администратор видит рабочую таблицу настроек."""
    page, base = browser_page
    login(page, base, team.director.user.username)
    page.goto(base + f"/candidates/{candidate['id']}/?tab=approval")
    page.get_by_label("Обязательный комментарий", exact=True).fill(
        "Проверено генеральным директором в браузере"
    )
    page.get_by_role("button", name="Сохранить моё решение", exact=True).click()
    expect(
        page.get_by_text("Проверено генеральным директором в браузере", exact=True)
    ).to_be_visible()
    page.screenshot(path=".tmp/browser/approval.png", full_page=True)
    page.locator(".header__account summary").click()
    page.get_by_role("button", name="Выйти", exact=True).click()
    login(page, base, team.admin.user.username)
    page.goto(base + "/integrations/")
    expect(page.get_by_role("heading", name="Настройки интеграций")).to_be_visible()
    expect(page.locator("table.table--settings")).to_have_count(10)
    page.screenshot(path=".tmp/browser/integrations.png", full_page=True)


@pytest.fixture
def oauth_provider(prepared_browser_data, request):
    """Заполняет реквизиты одного провайдера до запуска браузера на изолированной БД."""
    slug, endpoint = request.param
    callback = f"https://ats.example.invalid/oauth/{slug}/"
    Integration.objects.filter(slug=slug).update(
        config={"enabled": True, "client_id": "test-client", "redirect_uri": callback},
        ciphertext=container.cipher().encrypt({"client_secret": "synthetic-oauth-secret"}),
    )
    return slug, endpoint, callback


@pytest.mark.parametrize(
    "oauth_provider",
    [
        ("hh", "https://hh.ru/oauth/authorize"),
        ("google_calendar", "https://accounts.google.com/o/oauth2/v2/auth"),
    ],
    indirect=True,
    ids=["hh", "google_calendar"],
)
def test_oauth_navigation_under_csp(oauth_provider, browser_page, team):
    """Chromium выполняет реальный переход, перехватывается только ответ внешнего сайта."""
    slug, endpoint, callback = oauth_provider
    page, base = browser_page
    login(page, base, team.admin.user.username)
    response = page.goto(base + "/integrations/")
    policy = response.headers["content-security-policy"].split(";")
    assert "form-action 'self'" in [rule.strip() for rule in policy]
    page.route(endpoint + "**", lambda route: route.fulfill(content_type="text/html", body="OAuth"))
    path = f"/oauth/{slug}/"
    form = page.locator(f'form[action="{path}"]')
    with page.expect_response(base + path, timeout=5000) as start:
        form.get_by_role("button", name="Авторизовать", exact=True).click()
    assert start.value.request.method == "POST"
    assert start.value.status == 200 and "application/json" in start.value.headers["content-type"]
    page.wait_for_url(endpoint + "**", timeout=5000)
    target = urlsplit(page.url)
    assert target._replace(query="").geturl() == endpoint
    params = parse_qs(target.query)
    assert params["client_id"] == ["test-client"] and params["redirect_uri"] == [callback]
    assert params["state"][0] and "client_secret" not in params


def test_oauth_start_errors_stay_on_settings(browser_page, team):
    """Пустые настройки и подмена адреса не уводят администратора со страницы интеграций."""
    page, base = browser_page
    login(page, base, team.admin.user.username)
    page.goto(base + "/integrations/")
    form = page.locator('form[action="/oauth/hh/"]')
    button = form.get_by_role("button", name="Авторизовать", exact=True)
    button.click()
    expect(form.get_by_role("alert")).to_contain_text("Сначала заполните")
    invalid_url = "https://hh.ru.example.invalid/oauth/authorize?state=test"
    page.route(
        base + "/oauth/hh/",
        lambda route: route.fulfill(json={"data": {"authorization_url": invalid_url}}),
    )
    button.click()
    expect(form.get_by_role("alert")).to_contain_text("Недопустимый адрес")
    expect(button).to_be_enabled()
    expect(page).to_have_url(base + "/integrations/")
