# src/interface/calendar.py
"""Скачивание независимого ICS приглашения через авторизующий application use case."""

from django.http import HttpResponse
from rest_framework.views import APIView

from interface.context import actor_context


class InterviewICSView(APIView):
    """Не обращается к календарным API и работает без внешних OAuth credentials."""

    service_factory = None

    def get(self, request, pk):
        """Выдаёт стабильное событие только пользователю с доступом к этому кандидату."""
        response = HttpResponse(
            self.service_factory().ics(actor_context(request), str(pk)),
            content_type="text/calendar; charset=utf-8",
        )
        response["Content-Disposition"] = 'attachment; filename="interview.ics"'
        return response
