# src/interface/middleware.py
"""Запрещает кэширование защищённых карточек и выдаёт базовую CSP без inline JavaScript."""

from __future__ import annotations


class PrivateResponseMiddleware:
    """Обрабатывает только HTTP-заголовки, не обращается к ORM."""

    def __init__(self, get_response):
        """Принимает следующий компонент Django middleware."""
        self.get_response = get_response

    def __call__(self, request):
        """Добавляет политику кэша и защиту ресурсов приложения."""
        response = self.get_response(request)
        if not request.path.startswith("/static/"):
            response["Cache-Control"] = "no-store, private"
        if not request.path.startswith("/admin/"):
            response["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
            )
        return response
