# src/config/urls.py
"""URL composition: все project endpoints используют CBV и внедрение готовых factories."""

from __future__ import annotations

from django.contrib import admin
from django.urls import path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from core import container
from interface import api, pages
from interface.calendar import InterviewICSView

page_dependencies = {
    "reader_factory": container.reader_router,
    "recruitment_factory": container.recruitment_service,
    "directory_factory": container.directory_service,
    "workflow_factory": container.workflow_service,
    "report_factory": container.report_service,
}
urlpatterns = [
    path("admin/", admin.site.urls),
    path("login/", pages.ProjectLoginView.as_view(), name="login"),
    path("logout/", pages.ProjectLogoutView.as_view(), name="logout"),
    path("health/live", pages.LivenessView.as_view()),
    path("health/ready", pages.ReadinessView.as_view(provider=container.readiness)),
    path("", pages.ProjectPage.as_view(page="board", **page_dependencies), name="board"),
    path(
        "vacancies/profile.xlsx",
        pages.TemplateDownloadView.as_view(
            provider=container.profile_template,
            permission="request_vacancy",
            filename="vacancy-profile.xlsx",
        ),
    ),
    path("vacancies/new/", pages.ProjectPage.as_view(page="new_vacancy", **page_dependencies)),
    path("vacancies/<uuid:pk>/", pages.ProjectPage.as_view(page="vacancy", **page_dependencies)),
    path("candidates/<uuid:pk>/", pages.ProjectPage.as_view(page="candidate", **page_dependencies)),
    path(
        "directories/import/", pages.ImportView.as_view(service_factory=container.directory_service)
    ),
    path(
        "directories/template/",
        pages.TemplateDownloadView.as_view(provider=container.directory_template),
    ),
    path(
        "actions/<str:area>/<str:action>/",
        pages.ActionView.as_view(router_factory=container.command_router),
    ),
    path(
        "actions/<str:area>/<str:pk>/<str:action>/",
        pages.ActionView.as_view(router_factory=container.command_router),
    ),
    path(
        "uploads/<uuid:vacancy_id>/",
        pages.UploadView.as_view(service_factory=container.recruitment_service),
    ),
    path(
        "documents/<uuid:pk>/",
        api.DownloadAPI.as_view(service_factory=container.recruitment_service),
    ),
    path(
        "candidates/<uuid:pk>/approval.pdf",
        api.ApprovalPDFAPI.as_view(service_factory=container.report_service),
    ),
    path(
        "oauth/<str:slug>/", pages.OAuthView.as_view(service_factory=container.integration_service)
    ),
    path(
        "interviews/<uuid:pk>/event.ics",
        InterviewICSView.as_view(service_factory=container.notification_service),
    ),
    path(
        "integrations/onec/directories/",
        pages.OrganizationSyncView.as_view(service_factory=container.organization_sync),
    ),
    path("api/v1/me/", api.MeAPI.as_view()),
    path(
        "api/v1/actions/<str:area>/<str:action>/",
        api.CommandAPI.as_view(router_factory=container.command_router),
    ),
    path(
        "api/v1/actions/<str:area>/<str:pk>/<str:action>/",
        api.CommandAPI.as_view(router_factory=container.command_router),
    ),
    path(
        "api/v1/uploads/<uuid:vacancy_id>/",
        api.UploadAPI.as_view(service_factory=container.recruitment_service),
    ),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema")),
]
for upload_kind in ("recording", "test_task", "resume"):
    urlpatterns.append(
        path(
            f"uploads/<uuid:vacancy_id>/{upload_kind}/",
            pages.UploadView.as_view(
                service_factory=container.recruitment_service, fixed_kind=upload_kind
            ),
        )
    )
for page in ("tasks", "hires", "reserve", "integrations", "analytics", "directories"):
    urlpatterns.append(path(page + "/", pages.ProjectPage.as_view(page=page, **page_dependencies)))
for resource in (
    "vacancies",
    "candidates",
    "processes",
    "tasks",
    "hires",
    "reserve",
    "directories",
    "integrations",
    "jobs",
    "analytics",
    "choices",
):
    urlpatterns.append(
        path(
            "api/v1/" + resource + "/",
            api.ReadAPI.as_view(resource=resource, reader_factory=container.reader_router),
        )
    )
    urlpatterns.append(
        path(
            "api/v1/" + resource + "/<str:pk>/",
            api.ReadAPI.as_view(resource=resource, reader_factory=container.reader_router),
        )
    )
