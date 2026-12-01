# src/infrastructure/hh.py
"""Клиент официального API HH: пагинация коллекций откликов и разрешённые действия."""

from __future__ import annotations

from urllib.parse import urlsplit

from domain.common import BusinessError


class HHAdapter:
    """Не парсит сайт и не выдумывает коллекции; URL действий берёт из ответа API."""

    def __init__(self, http):
        """Получает HTTP с лимитом размера, HTTPS и запретом redirects."""
        self.http = http

    def request(self, method: str, url: str, config: dict, token: str, **kwargs):
        """Credentials передаются только фиксированному api.hh.ru без userinfo и fragment."""
        if url.startswith("/"):
            url = "https://api.hh.ru" + url
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != "api.hh.ru" or parsed.fragment:
            raise BusinessError("hh_url", "HH вернул неподтверждённый API URL.", 502)
        response = self.http.request(
            method,
            url,
            headers={"Authorization": "Bearer " + token, "HH-User-Agent": config["user_agent"]},
            timeout=config["timeout_seconds"],
            **kwargs,
        )
        return response.json() if response.content else {}

    def me(self, config: dict, token: str) -> dict:
        """Проверяет OAuth работодателя; applicant token не считается готовой интеграцией."""
        data = self.request("GET", "/me", config, token)
        if not data.get("is_employer"):
            raise BusinessError("hh_not_employer", "Нужна OAuth-авторизация работодателя.", 409)
        return data

    def responses(self, config: dict, token: str, vacancy_id: str):
        """Перебирает фактические коллекции с ограниченной пагинацией; повтор безопасен по ID."""
        collections = self.request(
            "GET", "/negotiations", config, token, params={"vacancy_id": vacancy_id}
        )
        seen = set()
        for collection in collections.get("collections", []):
            for page in range(50):
                result = self.request(
                    "GET",
                    collection["url"],
                    config,
                    token,
                    params={"vacancy_id": vacancy_id, "page": page, "per_page": 100},
                )
                for item in result.get("items", []):
                    if str(item["id"]) not in seen:
                        seen.add(str(item["id"]))
                        yield item
                if page + 1 >= int(result.get("pages", 1)):
                    break
            else:
                raise BusinessError(
                    "hh_page_limit",
                    "Коллекция HH превысила 50 страниц; нужен отдельный ограниченный импорт.",
                    409,
                )

    def resume(self, config: dict, token: str, resume_id: str) -> dict:
        """Получает полный документ в пределах реально выданного тарифом доступа."""
        if not resume_id.isalnum():
            raise BusinessError("hh_resume_id", "Некорректный ID резюме.")
        return self.request("GET", "/resumes/" + resume_id, config, token)

    def action(
        self, config: dict, token: str, response_id: str, action_id: str, arguments: dict
    ) -> dict:
        """Исполняет только действие, которое HH разрешил в текущем состоянии отклика."""
        if not response_id.isdigit():
            raise BusinessError("hh_response_id", "Некорректный ID отклика.")
        negotiation = self.request("GET", "/negotiations/" + response_id, config, token)
        actions = negotiation.get("actions", [])
        action = next((row for row in actions if row.get("id") == action_id), None)
        if not action or action.get("enabled") is False:
            raise BusinessError(
                "hh_action_unavailable", "HH не разрешает это действие для отклика.", 409
            )
        permitted = {row["id"] for row in action.get("arguments", [])}
        if set(arguments) - permitted:
            raise BusinessError(
                "hh_action_arguments", "Переданы аргументы вне текущего контракта действия."
            )
        return self.request("PUT", action["url"], config, token, data=arguments)
