# src/interface/commands.py
"""Общий транспортный диспетчер HTML/REST; бизнес-проверки выполняются только use cases."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from domain.common import BusinessError
from interface import forms
from interface.directory_forms import DirectoryForm


def json_values(value):
    """Приводит результаты валидации HTTP к простым DTO без Django-объектов."""
    if isinstance(value, dict):
        return {key: json_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [json_values(item) for item in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value) if isinstance(value, Decimal) else value


class CommandRouter:
    """Вызывает внедрённые application factories одинаково из HTML и REST API."""

    def __init__(
        self,
        recruitment_factory,
        workflow_factory,
        directory_factory,
        integration_factory,
        notification_factory,
    ):
        """Не создаёт concrete adapters; factories приходят из URL composition."""
        self.recruitment_factory, self.workflow_factory = recruitment_factory, workflow_factory
        self.directory_factory, self.integration_factory, self.notification_factory = (
            directory_factory,
            integration_factory,
            notification_factory,
        )

    def form_data(self, actor, data) -> dict:
        """Проверяет обычные HTML Forms и преобразует повторяемые строки маршрута."""
        mode = data.get("form", "")
        values = {
            key: value
            for key, value in data.items()
            if key not in ("csrfmiddlewaretoken", "next", "form")
        }
        if mode == "route":
            keys = ("title", "assignee_id", "role", "kind", "required")
            columns = [data.getlist("route_" + key) for key in keys]
            values = {
                "route": [
                    {
                        key: value == "true" if key == "required" else value
                        for key, value in zip(keys, row, strict=True)
                    }
                    for row in zip(*columns, strict=True)
                ]
            }
            for i, step in enumerate(values["route"]):
                for key in ("employee_id", "role_name"):
                    column = data.getlist("route_" + key)
                    if i < len(column) and column[i]:
                        step[key] = column[i]
            return values
        directory = self.directory_factory()
        form = None
        if mode == "vacancy":
            form = forms.VacancyForm(data, choices=directory.choices(actor))
        elif mode == "candidate":
            form = forms.CandidateForm(data, salary_allowed=actor.allows("view_salary"))
        elif mode == "questionnaire":
            form = forms.QuestionnaireForm(data, salary_allowed=actor.allows("view_salary"))
        elif mode == "profile":
            form = forms.ProfileForm(data, salary_allowed=actor.allows("view_salary"))
        elif mode == "interview":
            form = forms.InterviewForm(data, users=directory.assignees(actor))
        elif mode == "offer":
            templates = directory.list(actor, "offer_templates")
            form = forms.OfferForm(data, templates=templates)
        elif mode == "question":
            form = forms.QuestionForm(data)
        elif mode == "directory":
            form = DirectoryForm(
                data,
                kind=data["directory_kind"],
                choices={
                    kind: directory.list(actor, kind)
                    for kind in ("units", "positions", "employees")
                },
            )
        if form:
            if not form.is_valid():
                raise BusinessError(
                    "form_validation",
                    "; ".join(
                        f"{form.fields[key].label}: {', '.join(errors)}"
                        for key, errors in form.errors.items()
                        if key in form.fields
                    ),
                )
            values = json_values(form.command() if hasattr(form, "command") else form.cleaned_data)
            if mode == "candidate":
                values.update({k: data[k] for k in ("submission_id", "draft_id") if data.get(k)})
                if values.get("desired_income") in (None, ""):
                    values.pop("desired_income", None)
            if mode in ("profile", "questionnaire"):
                values = {mode if mode == "profile" else "questionnaire": values}
            if mode == "profile":
                if not data.get("work_mode"):
                    values["profile"].pop("work_mode", None)
                if "it_template_id" in data:
                    values["profile"]["it_template_id"] = data.get("it_template_id") or None
                if data.get("employment_type"):
                    values["employment_type"] = data["employment_type"]
                if data.get("customer_employee_id"):
                    values["customer_employee_id"] = data["customer_employee_id"]
            if mode == "directory":
                if data["directory_kind"] == "routes":
                    route_data = data.copy()
                    route_data["form"] = "route"
                    values["data"]["route"] = self.form_data(actor, route_data)["route"]
                values = {
                    "directory_kind": data["directory_kind"],
                    "values": values,
                    "entry_id": data.get("entry_id") or None,
                }
        if mode == "integration":
            from application.integration_schema import SCHEMAS

            model = SCHEMAS[data["slug"]]()
            values = {
                key: data.get(key) in ("on", "true", True)
                if isinstance(getattr(model, key), bool)
                else data.get(key, "")
                for key in model.model_fields
            }
            values = {"slug": data["slug"], "values": values, "clear": data.getlist("clear")}
        if mode == "interview_answers":
            values = {
                "interview_id": data["interview_id"],
                "answers": {
                    key.removeprefix("answer_"): value
                    for key, value in data.items()
                    if key.startswith("answer_")
                },
                "scores": {
                    key.removeprefix("score_"): int(value)
                    for key, value in data.items()
                    if key.startswith("score_") and value
                },
            }
        if mode == "interview_change" and data.get("action") == "reschedule":
            for key in ("starts_at", "ends_at"):
                field = forms.InterviewForm.base_fields[key]
                values[key] = field.clean(data.get(key)).isoformat()
        if mode == "hh_action":
            values["arguments"] = {
                key.removeprefix("arg_"): value
                for key, value in data.items()
                if key.startswith("arg_") and value
            }
        if mode == "question" and data.get("question_id"):
            values["question_id"] = data["question_id"]
            if data.get("review") in ("accept", "reject"):
                values.update(confirmed=True, active=data["review"] == "accept")
        if mode == "screening_flags":
            values = {
                "stop_factors": [
                    line.strip()
                    for line in data.get("stop_factors", "").splitlines()
                    if line.strip()
                ],
                "stop_explanation": data.get("stop_explanation", ""),
                "screening_required": data.get("screening_required") == "on",
            }
        if mode == "test":
            values = {
                "test_task": {
                    "days": int(data.get("days", 7)),
                    "criteria": data.get("criteria", ""),
                    "document_ids": data.getlist("document_ids"),
                }
            }
        if mode == "it_template":
            values = {
                "it_template": {
                    key: [v.strip() for v in data.getlist(key) if v.strip()]
                    for key in (
                        "software",
                        "hardware",
                        "access",
                        "network",
                        "email",
                        "domain",
                        "sim",
                    )
                }
            }
        for key in ("headcount", "days", "hours", "order", "score"):
            if key in values and values[key] != "":
                values[key] = int(values[key])
        if mode == "it":
            values = {
                "action": data.get("action", "save"),
                "data": {
                    key: data.get(key, "").splitlines()
                    if key
                    in ("software", "hardware", "access", "network", "email", "domain", "sim")
                    else data[key]
                    for key in (
                        "software",
                        "hardware",
                        "access",
                        "network",
                        "email",
                        "domain",
                        "sim",
                        "start_date",
                        "location",
                        "extra",
                        "comment",
                    )
                    if key in data
                },
            }
        return values

    def execute(self, actor, area: str, action: str, pk: str | None, data: dict):
        """Маршрутизирует только явно перечисленные команды; произвольный getattr запрещён."""
        if area == "vacancy":
            service = self.recruitment_factory()
            if action == "create":
                return service.create_vacancy(actor, data)
            if action == "claim":
                return service.claim(actor, pk)
            if action == "close":
                return service.close_vacancy(actor, pk, data.get("comment", ""))
            if action == "update":
                return service.update_vacancy(actor, pk, data)
            if action == "candidate":
                return service.create_candidate(actor, pk, data)
            if action in ("discard-resume", "remove-test-file"):
                return service.discard_document(
                    actor,
                    pk,
                    data["document_id"],
                    "resume" if action == "discard-resume" else "test_task",
                )
            if action == "question":
                return service.save_question(actor, pk, data, data.get("question_id"))
        elif area == "candidate":
            recruitment, workflow, notifications = (
                self.recruitment_factory(),
                self.workflow_factory(),
                self.notification_factory(),
            )
            operations = {
                "update": lambda: recruitment.update_candidate(actor, pk, data),
                "schedule": lambda: recruitment.schedule_interview(actor, pk, data),
                "change-interview": lambda: recruitment.change_interview(
                    actor, pk, data["interview_id"], data
                ),
                "complete-interview": lambda: recruitment.complete_interview(
                    actor, pk, data["interview_id"], data
                ),
                "opinion": lambda: recruitment.opinion(actor, pk, data),
                "submit": lambda: workflow.submit(actor, pk, data.get("kind", "candidate"), data),
                "offer": lambda: workflow.save_offer(actor, pk, data),
                "budget": lambda: workflow.save_budget(actor, pk, data),
                "sign": lambda: workflow.sign_offer(actor, pk, data.get("document_id") or None),
                "reserve": lambda: workflow.reserve_action(
                    actor, pk, data["action"], data["comment"], data.get("vacancy_id") or None
                ),
                "screening": lambda: notifications.confirm_screening(
                    actor, pk, data["document_id"], data["comment"]
                ),
                "send": lambda: notifications.send(actor, pk, data["kind"], data),
                "export": lambda: notifications.export_offer(actor, pk, data["format"]),
                "evaluate": lambda: notifications.evaluate_assignment(actor, pk, data),
                "hh": lambda: notifications.hh_command(actor, pk, data["kind"], data),
                "erase": lambda: workflow.erase_candidate(actor, pk, data["confirmation"]),
            }
            if action in operations:
                return operations[action]()
        elif area == "approval":
            service = self.workflow_factory()
            if action == "decide":
                return service.decide(actor, pk, data["step_id"], data["decision"], data["comment"])
            if action == "start":
                return service.start_step(actor, pk, data["step_id"])
            if action == "revoke":
                return service.revoke(actor, pk, data["step_id"], data["comment"])
        elif area == "hire":
            service = self.workflow_factory()
            if action == "update":
                return service.update_hire(actor, pk, data)
            if action == "check":
                return service.complete_checklist(actor, pk, data["item_id"])
            if action == "assign-checklist":
                return service.assign_checklist(actor, pk, data["item_id"], data)
            if action == "frd":
                return service.mark_frd(actor, pk, data.get("comment", ""))
            if action == "it":
                return service.it_action(actor, pk, data["action"], data.get("data", {}))
        elif area == "directory":
            if action == "save":
                return self.directory_factory().save(
                    actor, data["directory_kind"], data["values"], data.get("entry_id")
                )
            if action in ("profile", "route"):
                return self.directory_factory().save(actor, "positions", data, pk)
        elif area == "integration":
            service, slug = self.integration_factory(), data.get("slug") or pk
            if action == "save":
                return service.save(actor, slug, data["values"], data.get("clear", []))
            if action in ("check", "test-email"):
                return service.check(actor, slug, test_email=action == "test-email")
            if action == "disconnect":
                return service.disconnect(actor, slug)
        elif area == "job":
            service = self.notification_factory()
            return service.job_action(actor, pk, action)
        raise BusinessError("unknown_action", "Неизвестное действие.", 404)
