# src/infrastructure/network.py
"""Операторские ограничения адресов, фиксированные внешние API и защита от SSRF."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

import httpx

from domain.common import BusinessError

FIXED_URLS = {
    "hh": "https://api.hh.ru",
    "google_calendar": "https://www.googleapis.com/calendar/v3",
    "yandex_calendar": "https://caldav.yandex.ru",
}


class NetworkPolicy:
    """Разделяет неизменяемые операторские endpoints и прикладные credentials."""

    def __init__(self, config):
        """Читает allowlist исключительно из типизированной инфраструктурной конфигурации."""
        self.config = config
        self.allowed = set(config.integration_allowed_hosts.split(","))

    def validate(self, slug: str, values: dict) -> None:
        """Ограничивает пользовательские адреса разрешёнными hosts без credentials и redirects."""
        if slug == "smtp":
            if values.get("host") not in self.allowed:
                raise BusinessError(
                    "host_forbidden", "SMTP host отсутствует в операторском allowlist."
                )
            for key in ("from_address", "test_recipient"):
                if values.get(key) and (
                    "@" not in values[key] or any(ch in values[key] for ch in "\r\n")
                ):
                    raise BusinessError("email_format", "Проверьте адрес электронной почты.")
        if slug in ("hh", "google_calendar") and values.get("redirect_uri"):
            url = urlsplit(values["redirect_uri"])
            trusted = {
                urlsplit(origin).netloc
                for origin in self.config.django_csrf_trusted_origins.split(",")
                if origin
            }
            if (
                url.netloc not in trusted
                or url.username
                or url.password
                or url.query
                or url.fragment
                or url.scheme not in ("http", "https")
            ):
                raise BusinessError(
                    "callback_forbidden",
                    "OAuth callback должен принадлежать утверждённому адресу приложения.",
                )
        if slug == "onec" and values.get("directory_url"):
            self.validate(slug, {"base_url": values["directory_url"]})
        if slug in ("kontur", "onec") and values.get("base_url"):
            url = urlsplit(values["base_url"])
            allowed = (
                set(self.config.onec_allowed_hosts.split(",")) if slug == "onec" else self.allowed
            )
            if (
                url.hostname not in allowed
                or url.username
                or url.password
                or url.query
                or url.fragment
                or url.scheme != "https"
                and not (slug == "onec" and self.config.onec_allow_http and url.scheme == "http")
            ):
                raise BusinessError(
                    "endpoint_forbidden", "Endpoint не входит в операторскую сетевую конфигурацию."
                )
            if slug == "onec" and (url.port or (443 if url.scheme == "https" else 80)) not in {
                int(port) for port in self.config.onec_allowed_ports.split(",")
            }:
                raise BusinessError("port_forbidden", "Порт отсутствует в операторском allowlist.")

    def check_onec_network(self, url: str) -> None:
        """Перед чтением справочников проверяет адреса разрешённого кадрового узла."""
        self.validate("onec", {"base_url": url})
        target = urlsplit(url)
        networks = [
            ipaddress.ip_network(s.strip(), strict=False)
            for s in self.config.onec_allowed_networks.split(",")
            if s.strip()
        ]
        try:
            addresses = socket.getaddrinfo(target.hostname, target.port, type=socket.SOCK_STREAM)
        except OSError:
            raise BusinessError(
                "onec_dns", "Не удалось разрешить адрес кадрового узла.", 503
            ) from None
        if not addresses or any(
            not any(ipaddress.ip_address(a[4][0]) in network for network in networks)
            for a in addresses
        ):
            raise BusinessError("onec_network", "Адрес 1С вне утверждённых сетей.")

    def assert_public_host(self, host: str) -> None:
        """Проверяет DNS публичного внешнего API перед передачей credentials."""
        if host not in self.allowed:
            raise BusinessError("host_forbidden", "Host не разрешён оператором.")
        addresses = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        if not addresses or any(
            not ipaddress.ip_address(item[4][0]).is_global for item in addresses
        ):
            raise BusinessError(
                "private_endpoint", "Внешний API разрешается во внутренний или служебный IP."
            )

    def description(self, slug: str) -> str:
        """Показывает безопасную операторскую конфигурацию без секретов."""
        config = self.config
        return {
            "docling": config.docling_base_url,
            "vlm": config.shared_vlm_base_url + "; модель " + config.shared_vlm_model,
            "embedding": config.shared_embedding_base_url
            + "; модель "
            + config.shared_embedding_model,
            "asr": "CPU; "
            + ("включён" if config.asr_enabled else "нужна проверка модели и качества"),
            "onec": "Разрешённые hosts: "
            + config.onec_allowed_hosts
            + "; кадровый контракт не подтверждён",
        }.get(slug, FIXED_URLS.get(slug, "Allowlist: " + config.integration_allowed_hosts))


class SafeHTTP:
    """Ограниченный HTTP-клиент для фиксированных официальных endpoints."""

    def __init__(self, policy: NetworkPolicy, max_bytes: int = 8 * 1024 * 1024):
        """Ограничивает размер ответа и запрещает автоматическое следование redirect."""
        self.policy, self.max_bytes = policy, max_bytes

    def request(self, method: str, url: str, *, internal: bool = False, **kwargs) -> httpx.Response:
        """Переводит сетевой сбой в независимую предметную ошибку для bounded retry."""
        try:
            return self._request(method, url, internal=internal, **kwargs)
        except (httpx.TimeoutException, httpx.NetworkError, socket.gaierror):
            raise BusinessError(
                "dependency_unavailable", "Интеграция недоступна или превысила таймаут.", 503
            ) from None

    def _request(
        self, method: str, url: str, *, internal: bool = False, **kwargs
    ) -> httpx.Response:
        """Не логирует URL с секретами или response body; возвращает bounded response."""
        parsed = urlsplit(url)
        if parsed.username or parsed.password:
            raise BusinessError("url_credentials", "Credentials в URL запрещены.")
        if not internal:
            if parsed.scheme != "https":
                raise BusinessError("https_required", "Для внешнего API требуется HTTPS.")
            self.policy.assert_public_host(parsed.hostname or "")
        timeout = kwargs.pop("timeout", 30)
        with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
            with client.stream(method, url, **kwargs) as response:
                content = bytearray()
                for chunk in response.iter_bytes():
                    content.extend(chunk)
                    if len(content) > self.max_bytes:
                        raise BusinessError(
                            "response_size", "Ответ интеграции превысил лимит.", 502
                        )
                if response.is_redirect:
                    raise BusinessError(
                        "redirect_forbidden", "Интеграция вернула непредусмотренный redirect.", 502
                    )
                result = httpx.Response(
                    response.status_code,
                    headers=response.headers,
                    content=bytes(content),
                    request=response.request,
                )
                if response.status_code >= 400:
                    raise BusinessError(
                        "external_http_" + str(response.status_code),
                        "Внешний сервис отклонил запрос. HTTP " + str(response.status_code),
                        502,
                    )
                return result
