# src/interface/api.py
"""Class-based REST API с внедрёнными фабриками; те же application операции обслуживают HTML."""

from __future__ import annotations

from django.http import FileResponse, HttpResponse
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from domain.common import BusinessError
from interface.context import actor_context


class ReadAPI(APIView):
    """Вызывает явно указанный application reader, не обращаясь к ORM."""

    reader_factory = None
    resource = "vacancies"

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request, pk=None):
        """Возвращает только авторизованные DTO запрошенного ресурса."""
        return Response(
            {
                "data": self.reader_factory().read(
                    actor_context(request), self.resource, pk, request.query_params.dict()
                )
            }
        )


class CommandAPI(APIView):
    """Список команд ограничен transport router; state/permission проверки находятся в application."""

    router_factory = None

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request, area, action, pk=None):
        """Принимает JSON-команду и возвращает фактический результат либо безопасную ошибку."""
        if not isinstance(request.data, dict):
            raise BusinessError("json_object", "Ожидается JSON-объект.")
        return Response(
            {
                "data": self.router_factory().execute(
                    actor_context(request), area, action, pk, dict(request.data)
                )
            }
        )


class UploadAPI(APIView):
    """Приватная загрузка материала кандидата либо вакансии."""

    service_factory = None

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request, vacancy_id):
        """Передаёт поток файла в ограниченное хранилище после application проверки прав."""
        upload = request.FILES.get("file")
        if not upload:
            raise BusinessError("file_required", "Выберите файл.")
        result = self.service_factory().upload(
            actor_context(request),
            str(vacancy_id),
            request.data.get("candidate_id") or None,
            request.data.get("kind", "other"),
            upload,
            upload.name,
            request.data.get("processing_basis", ""),
        )
        return Response({"data": result}, status=201)


class DownloadAPI(APIView):
    """Защищённое скачивание оригиналов без прямого MEDIA_URL."""

    service_factory = None

    @extend_schema(responses=OpenApiTypes.BINARY)
    def get(self, request, pk):
        """Повторно проверяет права на объект и чувствительный тип документа."""
        stream, name = self.service_factory().download(actor_context(request), str(pk))
        return FileResponse(stream, as_attachment=True, filename=name)


class ApprovalPDFAPI(APIView):
    """Печать карточки согласования с теми же ограничениями полей, что и HTML."""

    service_factory = None

    @extend_schema(responses=OpenApiTypes.BINARY)
    def get(self, request, pk):
        """Формирует русскоязычный PDF только доступного текущему пользователю кандидата."""
        response = HttpResponse(
            self.service_factory().approval_pdf(actor_context(request), str(pk)),
            content_type="application/pdf",
        )
        response["Content-Disposition"] = 'inline; filename="approval.pdf"'
        return response


class MeAPI(APIView):
    """Минимальная identity без credentials и приватных полей пользователя."""

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request):
        """Показывает эффективные предметные разрешения текущей сессии."""
        actor = actor_context(request)
        return Response(
            {
                "data": {
                    "id": actor.id,
                    "name": request.user.get_full_name() or request.user.username,
                    "permissions": sorted(actor.permissions),
                    "administrator": actor.admin,
                }
            }
        )
