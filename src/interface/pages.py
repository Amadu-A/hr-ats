# src/interface/pages.py
"""Серверные Django CBV и PRG-формы; HTTP не содержит бизнес-переходов или ORM."""

from __future__ import annotations

import secrets
import time

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView, LogoutView
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import TemplateView

from domain.common import BusinessError
from domain.recruitment import CANDIDATE_STATES, VACANCY_STATES
from interface.context import actor_context, capabilities
from interface.directory_forms import KINDS, DirectoryForm
from interface.forms import (
    CandidateForm,
    InterviewForm,
    OfferForm,
    ProfileForm,
    QuestionForm,
    QuestionnaireForm,
    VacancyForm,
)

VACANCY_TABS = {
    "profile": "Профиль",
    "candidates": "Кандидаты",
    "questions": "Вопросы к собеседованию",
    "test": "Тестовое задание",
    "route": "Маршрут",
    "it": "Заявка в IT",
    "history": "История",
}
CANDIDATE_TABS = {
    "questionnaire": "Анкета",
    "interview": "Вопрос–ответ",
    "skills": "ЗУН и оценка",
    "opinions": "Мнения интервьюеров",
    "approval": "Согласование",
    "test": "Тестовое",
    "offer": "Оффер",
}
IT_FIELDS = [
    ("software", "ПО"),
    ("hardware", "Оборудование"),
    ("access", "Доступы"),
    ("network", "Сетевые ресурсы"),
    ("email", "Корпоративная почта"),
    ("domain", "Доменная учётная запись"),
    ("sim", "SIM"),
]


def return_url(request, default="/") -> str:
    """Не допускает открытого redirect через POST-параметр next."""
    target = request.POST.get("next", default)
    return (
        target
        if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()})
        and target.startswith("/")
        else default
    )


class ProjectLoginView(LoginView):
    """Штатная session authentication Django с CSRF."""

    template_name = "pages/login.html"
    redirect_authenticated_user = True


class ProjectLogoutView(LogoutView):
    """Завершение сессии допускается только POST-запросом."""


class ProjectPage(LoginRequiredMixin, TemplateView):
    """SSR-страницы используют только внедрённые application factories и готовые DTO."""

    page = "board"
    reader_factory = None
    recruitment_factory = None
    directory_factory = None
    workflow_factory = None
    report_factory = None

    def get(self, request, *args, **kwargs):
        """Преобразует ожидаемый запрет чтения в русскую страницу без раскрытия данных."""
        try:
            return super().get(request, *args, **kwargs)
        except BusinessError as error:
            return render(
                request,
                "pages/error.html",
                {"title": "Доступ к странице", "error": error.message},
                status=error.status,
            )

    def get_template_names(self):
        """Выбирает шаблон из фиксированной конфигурации URL, не из пользовательского пути."""
        return ["pages/" + self.page + ".html"]

    def get_context_data(self, **kwargs):
        """Готовит формы и подписи из уже авторизованных DTO."""
        context = super().get_context_data(**kwargs)
        actor, filters = actor_context(self.request), self.request.GET.dict()
        context.update(
            page=self.page,
            can=capabilities(actor),
            vacancy_states=VACANCY_STATES,
            candidate_states=CANDIDATE_STATES,
            it_fields=IT_FIELDS,
            export_formats=["docx", "xlsx", "pdf"],
            budget_fields=[
                ("rate", "Часовая ставка"),
                ("tickets_in", "Билет туда"),
                ("tickets_out", "Билет обратно"),
                ("housing", "Жильё"),
                ("allowances", "Надбавки"),
            ],
        )
        reader = self.reader_factory()
        if self.page == "board":
            vacancies = reader.read(actor, "vacancies", None, filters)
            context.update(
                title="Подбор персонала",
                columns=[
                    {
                        "key": key,
                        "title": title,
                        "vacancies": [row for row in vacancies if row["status"] == key],
                    }
                    for key, title in VACANCY_STATES.items()
                ],
                total=len(vacancies),
            )
        elif self.page == "new_vacancy":
            choices = self.directory_factory().choices(actor)
            context.update(
                title="Новая заявка на подбор", form=VacancyForm(choices=choices), choices=choices
            )
        elif self.page == "vacancy":
            vacancy = reader.read(actor, "vacancies", self.kwargs["pk"], {})
            tab = filters.get("tab", "profile")
            tab = tab if tab in VACANCY_TABS else "profile"
            context.update(
                title=vacancy["title"],
                vacancy=vacancy,
                tabs=VACANCY_TABS,
                tab=tab,
                candidate_form=CandidateForm(),
                profile_form=ProfileForm(
                    profile=vacancy["profile"], salary_allowed=actor.allows("view_salary")
                ),
                question_form=QuestionForm(),
            )
            if actor.allows("edit_profile"):
                context["users"] = self.directory_factory().assignees(actor)
            if actor.allows("recruit"):
                context["reserve_matches"] = self.report_factory().reserve_matches(
                    actor, vacancy["id"]
                )
        elif self.page == "candidate":
            candidate_id = str(self.kwargs["pk"])
            candidate = reader.read(actor, "candidates", candidate_id, {})
            tab = filters.get("tab", "questionnaire")
            tab = tab if tab in CANDIDATE_TABS else "questionnaire"
            context.update(
                title=candidate["full_name"],
                candidate=candidate,
                processes=reader.read(actor, "processes", candidate_id, {}),
                tabs=CANDIDATE_TABS,
                tab=tab,
                questionnaire_form=QuestionnaireForm(
                    initial=candidate["questionnaire"], salary_allowed=actor.allows("view_salary")
                ),
            )
            if any(actor.allows(permission) for permission in ("recruit", "interview", "decide")):
                context["users"] = self.directory_factory().assignees(actor)
            if actor.allows("recruit"):
                context["interview_form"] = InterviewForm(users=context["users"])
                offer = context["processes"]["offer"] or {}
                templates = (
                    self.directory_factory().list(actor, "offer_templates")
                    if actor.allows("manage_directory")
                    else []
                )
                context["offer_form"] = OfferForm(
                    initial=offer.get("data", {}), templates=templates
                )
        elif self.page in ("tasks", "hires", "reserve", "integrations", "analytics"):
            context["data"] = reader.read(actor, self.page, None, filters)
            context["title"] = {
                "tasks": "Мои согласования",
                "hires": "Новые сотрудники",
                "reserve": "Резерв кадров",
                "integrations": "Настройки интеграций",
                "analytics": "Аналитика подбора",
            }[self.page]
            if self.page in ("hires", "reserve") and actor.allows("recruit"):
                context["vacancies"] = reader.read(actor, "vacancies", None, {})
            if self.page == "hires" and (actor.allows("onboard") or actor.allows("recruit")):
                context["users"] = self.directory_factory().assignees(actor)
            if self.page == "analytics":
                context["vacancies"] = reader.read(actor, "vacancies", None, {})
                context["units"] = list(
                    {
                        row["unit_id"]: {"id": row["unit_id"], "name": row["unit_name"]}
                        for row in context["vacancies"]
                    }.values()
                )
        elif self.page == "directories":
            kind = filters.get("kind", "units")
            if kind not in KINDS:
                raise BusinessError("directory_kind", "Неизвестный справочник.", 404)
            entries = reader.read(actor, "directories", kind, {})
            entry = next((row for row in entries if row["id"] == filters.get("edit")), None)
            choices = {
                key: self.directory_factory().list(actor, key)
                for key in ("units", "positions", "employees")
            }
            context["users"] = self.directory_factory().assignees(actor)
            context.update(
                title="Справочники",
                kinds=KINDS,
                kind=kind,
                entries=entries,
                entry=entry,
                choices=choices,
                form=DirectoryForm(kind=kind, choices=choices, entry=entry),
                profile_form=ProfileForm(
                    profile=(entry or {}).get("profile", {}),
                    salary_allowed=actor.allows("view_salary"),
                ),
            )
        return context


class ActionView(LoginRequiredMixin, View):
    """HTML PRG-адаптер того же command router, который обслуживает REST."""

    router_factory = None

    def post(self, request, area, action, pk=None):
        """Валидирует поля формы, показывает понятную ошибку и возвращает пользователя к карточке."""
        try:
            router, actor = self.router_factory(), actor_context(request)
            data = router.form_data(actor, request.POST)
            if area == "vacancy" and action == "create" and request.FILES.get("profile_file"):
                data["_profile_file"] = request.FILES["profile_file"]
            result = router.execute(actor, area, action, str(pk) if pk else None, data)
            if area == "vacancy" and action == "create":
                return redirect("/vacancies/" + result["id"] + "/")
            if area == "vacancy" and action == "candidate":
                return redirect("/candidates/" + result["id"] + "/")
            messages.success(
                request,
                "Задание поставлено в очередь."
                if isinstance(result, dict) and result.get("status") == "queued"
                else "Изменения сохранены.",
            )
        except BusinessError as error:
            messages.error(request, error.message)
        except (ValueError, KeyError, TypeError, ValidationError):
            messages.error(request, "Проверьте обязательные поля и формат значений.")
        except IntegrityError:
            messages.error(
                request, "Конкурирующее изменение или дубликат записи. Обновите страницу."
            )
        return redirect(return_url(request))


class UploadView(LoginRequiredMixin, View):
    """HTML-загрузка оригинала с обычной CSRF-защищённой формой."""

    service_factory = None

    def post(self, request, vacancy_id):
        """Передаёт поток в application и не читает его целиком в transport."""
        try:
            upload = request.FILES.get("file")
            if not upload:
                raise BusinessError("file_required", "Выберите файл до 200 МБ.")
            self.service_factory().upload(
                actor_context(request),
                str(vacancy_id),
                request.POST.get("candidate_id") or None,
                request.POST.get("kind", "other"),
                upload,
                upload.name,
                request.POST.get("processing_basis", ""),
            )
            messages.success(
                request, "Оригинал сохранён. Для AI-материалов создано фоновое задание."
            )
        except BusinessError as error:
            messages.error(request, error.message)
        return redirect(return_url(request))


class ImportView(LoginRequiredMixin, View):
    """Предварительный просмотр и явное применение справочника из PDF/XLSX."""

    service_factory = None

    def post(self, request):
        """Показывает реальный результат импорта и не создаёт пользователей из сотрудников."""
        try:
            upload = request.FILES.get("file")
            if not upload or upload.size > 10 * 1024 * 1024:
                raise BusinessError("import_file", "Выберите файл PDF/XLSX до 10 МБ.")
            result = self.service_factory().import_file(
                actor_context(request),
                upload.read(),
                upload.name,
                apply=request.POST.get("apply") == "yes",
                overwrite=request.POST.get("overwrite") == "yes",
            )
            return render(
                request,
                "pages/import_report.html",
                {"title": "Результат импорта", "report": result},
            )
        except BusinessError as error:
            messages.error(request, error.message)
            return redirect("/directories/")


class TemplateDownloadView(LoginRequiredMixin, View):
    """Скачивание синтетического шаблона импорта без корпоративных данных."""

    provider = None

    def get(self, request):
        """Проверяет право управления справочниками до формирования XLSX."""
        actor_context(request).require("manage_directory")
        response = HttpResponse(
            self.provider(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = 'attachment; filename="directory-template.xlsx"'
        return response


class OAuthView(LoginRequiredMixin, View):
    """OAuth начинается POST-запросом; callback защищён одноразовым session-bound state с TTL."""

    service_factory = None

    def post(self, request, slug):
        """Сохраняет случайный state в серверной сессии, не помещая credentials в URL."""
        try:
            state = secrets.token_urlsafe(32)
            target = self.service_factory().authorization_url(actor_context(request), slug, state)
            request.session["oauth:" + slug] = {"state": state, "expires": time.time() + 600}
            return redirect(target)
        except BusinessError as error:
            messages.error(request, error.message)
            return redirect("/integrations/")

    def get(self, request, slug):
        """Проверяет одноразовый state и передаёт code только серверному адаптеру обмена токенов."""
        saved = request.session.pop("oauth:" + slug, {})
        try:
            if (
                saved.get("expires", 0) < time.time()
                or not secrets.compare_digest(saved.get("state", ""), request.GET.get("state", ""))
                or not request.GET.get("code")
            ):
                raise BusinessError(
                    "oauth_state", "OAuth state отсутствует, просрочен или не совпадает."
                )
            self.service_factory().authorize(actor_context(request), slug, request.GET["code"])
            messages.success(request, "Авторизация сохранена. Выполните проверку подключения.")
        except BusinessError as error:
            messages.error(request, error.message)
        return redirect("/integrations/")


class LivenessView(View):
    """Доступность HTTP-процесса без внешних зависимостей."""

    def get(self, request):
        """Возвращает стабильный liveness JSON."""
        return JsonResponse({"status": "alive"})


class ReadinessView(View):
    """Готовность ручной работы ATS; опциональные AI и внешние API проверяются отдельно."""

    provider = None

    def get(self, request):
        """Возвращает 503 при недоступной БД или private volume без раскрытия секретов."""
        states = self.provider()
        ready = all(states.values())
        return JsonResponse(
            {"status": "ready" if ready else "not_ready", "dependencies": states},
            status=200 if ready else 503,
        )
