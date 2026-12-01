# src/infrastructure/oauth.py
"""Серверный OAuth официальных HH и Google endpoints; токены никогда не передаются браузеру."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from domain.common import BusinessError

TOKEN_URLS = {
    "hh": "https://api.hh.ru/token",
    "google_calendar": "https://oauth2.googleapis.com/token",
}


class OAuthClient:
    """Обменивает код и обновляет токены с ограниченным timeout без redirect."""

    def __init__(self, http):
        """Принимает ограниченный HTTP порт."""
        self.http = http

    def exchange(self, slug: str, config: dict, secrets: dict, code: str) -> dict:
        """Обменивает одноразовый code; state проверяется transport-слоем до вызова."""
        return self._token(
            slug,
            {
                "grant_type": "authorization_code",
                "code": code,
                "client_id": config["client_id"],
                "client_secret": secrets["client_secret"],
                "redirect_uri": config["redirect_uri"],
            },
        )

    def refresh(self, slug: str, config: dict, secrets: dict) -> dict:
        """Обновляет серверный access token по сохранённому refresh token."""
        if not secrets.get("refresh_token"):
            raise BusinessError(
                "authorization_required", "Требуется повторная OAuth-авторизация.", 409
            )
        return self._token(
            slug,
            {
                "grant_type": "refresh_token",
                "refresh_token": secrets["refresh_token"],
                "client_id": config["client_id"],
                "client_secret": secrets["client_secret"],
            },
        )

    def _token(self, slug: str, data: dict) -> dict:
        """Валидирует обязательные поля ответа и сохраняет только разрешённые значения."""
        if slug not in TOKEN_URLS:
            raise BusinessError("oauth_slug", "Неизвестный OAuth provider.")
        value = self.http.request("POST", TOKEN_URLS[slug], data=data).json()
        if not isinstance(value.get("access_token"), str) or not value["access_token"]:
            raise BusinessError("oauth_response", "OAuth provider не вернул access token.", 502)
        result = {key: value[key] for key in ("access_token", "refresh_token") if value.get(key)}
        result["expires_at"] = (
            datetime.now(UTC) + timedelta(seconds=int(value.get("expires_in", 3600)))
        ).isoformat()
        return result
