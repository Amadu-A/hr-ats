# src/interface/pages.py
"""Серверные Django CBV и PRG-формы; HTTP не содержит бизнес-переходов или ORM."""

from __future__ import annotations

import secrets
import time
from uuid import uuid4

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
from domain.vacancy import IT_FIELDS as IT_LABELS
from domain.vacancy import WORK_MODES, it_items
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
    "candidates": "Кандидаты",
    "profile": "Профиль вакансии",
    "settings": "Настройка",
    "history": "История",
}
SETTINGS_TABS = {
    "questions": "Вопросы к собеседованию",
    "test": "Тестовое задание",
    "route": "Кто согласует",
    "it": "Шаблон заявки в IT",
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
            it_fields=IT_LABELS.items(),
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
            default = "profile" if vacancy["status"] == "new" else "candidates"
            requested = filters.get("tab", default)
            main_tab = "settings" if requested in SETTINGS_TABS else requested
            if main_tab not in VACANCY_TABS:
                main_tab = default
            tab = filters.get("section", requested) if main_tab == "settings" else main_tab
            if main_tab == "settings" and tab not in SETTINGS_TABS:
                tab = "route"
            draft = None
            if filters.get("draft"):
                draft = self.recruitment_factory().resume_draft(
                    actor, vacancy["id"], filters["draft"]
                )
            context.update(
                main_tab=main_tab,
                settings_tabs={k: SETTINGS_TABS[k] for k in ("route", "questions", "test", "it")},
                work_modes=WORK_MODES,
                submission_id=str(uuid4()),
                draft=draft,
                editable=vacancy["status"] != "closed",
                editor=filters.get("edit"),
                test_files=[d for d in vacancy["documents"] if d["kind"] == "test_task"],
                recordings=[d for d in vacancy["documents"] if d["kind"] == "recording"],
                it_groups=[
                    (k, name, it_items(vacancy["it_template"].get(k)))
                    for k, name in IT_LABELS.items()
                ],
            )
            context.update(
                title=vacancy["title"],
                vacancy=vacancy,
                tabs=VACANCY_TABS,
                tab=tab,
                candidate_form=CandidateForm(
                    initial=draft["fields"] if draft else {},
                    salary_allowed=actor.allows("view_salary"),
                ),
                profile_form=ProfileForm(
                    profile=vacancy["profile"], salary_allowed=actor.allows("view_salary")
                ),
                question_form=QuestionForm(),
            )
            context["profile_form"].fields.pop("work_mode", None)
            context["route_sections"] = (
                ("interview", "Собеседуют"),
                ("preapproval", "Предсогласование"),
                ("approval", "Согласуют по порядку"),
            )
            gd = [
                s
                for s in vacancy["route"]
                if s.get("role") == "director" and s.get("kind") == "interview"
            ]
            context["director_interview"] = (
                ("Обязательно" if any(s.get("required", True) for s in gd) else "По желанию")
                if gd
                else "Не предусмотрено"
            )
            if actor.allows("view_salary"):
                from domain.recruitment import money

                column = (
                    "remote_after" if vacancy["employment_type"] == "remote" else "onsite_after"
                )
                amounts = [
                    money(r[column])
                    for r in vacancy["profile"].get("salary_matrix", [])
                    if r.get(column) not in ("", None)
                ]
                if amounts:
                    low, high = min(amounts), max(amounts)
                    context["salary_summary"] = (
                        f"{low:f}" if low == high else f"{low:f} – {high:f}"
                    ) + " ₽"
            if actor.allows("edit_profile"):
                if actor.allows("manage_directory"):
                    context["employees"] = self.directory_factory().list(actor, "employees")
                    context["positions"] = self.directory_factory().list(actor, "positions")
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
                    initial={
                        "work_mode": "remote"
                        if candidate["vacancy"]["employment_type"] == "remote"
                        else "onsite",
                        **offer.get("data", {}),
                    },
                    templates=templates,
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
            kind = filters.get("kind", "routes")
            if kind not in KINDS:
                raise BusinessError("directory_kind", "Неизвестный справочник.", 404)
            entries = reader.read(actor, "directories", kind, {})
            if kind == "routes" and filters.get("q"):
                entries = [r for r in entries if filters["q"].casefold() in r["name"].casefold()]
            entry = next((row for row in entries if row["id"] == filters.get("edit")), None)
            choices = {
                key: self.directory_factory().list(actor, key)
                for key in ("units", "positions", "employees")
            }
            context["users"] = self.directory_factory().assignees(actor)
            units = {r["id"]: r for r in choices["units"]}
            employees = {r["id"]: r for r in choices["employees"]}
            for row in entries:
                row["unit_name"] = units.get(row.get("unit_id"), {}).get("path", "")
                row["manager_name"] = employees.get(row.get("manager_id"), {}).get("full_name", "")
            context.update(
                primary_kinds={
                    k: KINDS[k] for k in ("routes", "stop_factors", "employees", "reasons")
                },
                advanced_kinds={
                    k: v
                    for k, v in KINDS.items()
                    if k not in ("routes", "stop_factors", "employees", "reasons")
                },
                employees=choices["employees"],
                positions=choices["positions"],
                it_templates=self.directory_factory().list(actor, "it_templates")
                if kind == "positions"
                else [],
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
            if area == "vacancy" and action == "create" and error.status < 403:
                choices = router.directory_factory().choices(actor)
                form = VacancyForm(request.POST, choices=choices)
                form.is_valid()
                field = {"position_unit": "position_id", "title_required": "title"}.get(
                    error.code, error.code
                )
                if error.code != "form_validation":
                    form.add_error(field if field in form.fields else None, error.message)
                return render(
                    request,
                    "pages/new_vacancy.html",
                    {
                        "title": "Новая заявка",
                        "page": "new_vacancy",
                        "choices": choices,
                        "form": form,
                        "can": capabilities(actor),
                    },
                    status=400,
                )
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
    fixed_kind = None

    def post(self, request, vacancy_id):
        """Передаёт поток в application и не читает его целиком в transport."""
        try:
            upload = request.FILES.get("file")
            if not upload:
                raise BusinessError("file_required", "Выберите файл до 200 МБ.")
            kind = self.fixed_kind or request.POST.get("kind", "other")
            document = self.service_factory().upload(
                actor_context(request),
                str(vacancy_id),
                request.POST.get("candidate_id") or None,
                kind,
                upload,
                upload.name,
                request.POST.get("processing_basis", ""),
            )
            if kind == "resume" and not request.POST.get("candidate_id"):
                return redirect(
                    f"/vacancies/{vacancy_id}/?tab=candidates&edit=candidate&draft={document['id']}"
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


class OrganizationSyncView(LoginRequiredMixin, View):
    """Показывает предварительный отчёт и подтверждает только просмотренный снимок."""

    service_factory = None

    def post(self, request):
        """Получает новый снимок только по явной команде оператора."""
        try:
            confirm = request.POST.get("apply") == "yes"
            if confirm and not request.POST.get("digest"):
                raise BusinessError("onec_review", "Сначала проверьте предварительный отчёт.")
            report = self.service_factory().run(
                actor_context(request),
                digest=request.POST.get("digest", "") if confirm else "",
                matches={k[6:]: v for k, v in request.POST.items() if k.startswith("match:") and v},
            )
            return render(
                request,
                "pages/organization_sync.html",
                {"title": "Справочники 1С", "report": report},
            )
        except BusinessError as error:
            messages.error(request, error.message)
            return redirect("/integrations/#onec")


class TemplateDownloadView(LoginRequiredMixin, View):
    """Скачивание синтетического шаблона импорта без корпоративных данных."""

    provider = None
    permission = "manage_directory"
    filename = "directory-template.xlsx"

    def get(self, request):
        """Проверяет право управления справочниками до формирования XLSX."""
        actor_context(request).require(self.permission)
        response = HttpResponse(
            self.provider(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = f'attachment; filename="{self.filename}"'
        return response


class OAuthView(LoginRequiredMixin, View):
    """OAuth начинается POST-запросом; callback защищён одноразовым session-bound state с TTL."""

    service_factory = None

    def post(self, request, slug):
        """Сохраняет state в сессии и возвращает браузеру адрес для отдельного перехода."""
        try:
            state = secrets.token_urlsafe(32)
            target = self.service_factory().authorization_url(actor_context(request), slug, state)
            request.session["oauth:" + slug] = {"state": state, "expires": time.time() + 600}
            return JsonResponse({"data": {"authorization_url": target}})
        except BusinessError as error:
            return JsonResponse(
                {"error": {"code": error.code, "message": error.message}}, status=error.status
            )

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
