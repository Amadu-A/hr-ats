# src/application/workflow.py
"""Государства согласований, офферов, стажировок и онбординга; решения принимает человек."""

from __future__ import annotations

from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from core.timing import timed
from domain.common import Actor, BusinessError
from domain.recruitment import approval_blockers, money, shift_budget, validate_route


class WorkflowService:
    """Проводит переходы в одной транзакции, используя снимки и назначенных исполнителей."""

    def __init__(self, repository, recruitment, directory, jobs, uow, audit, clock):
        """Принимает порты, часы и persistence через composition root."""
        self.repository, self.recruitment, self.directory = repository, recruitment, directory
        self.jobs, self.uow, self.audit, self.clock = jobs, uow, audit, clock

    def tasks(self, actor: Actor) -> dict:
        """Возвращает только назначенные текущему пользователю согласования и встречи."""
        if not (actor.allows("decide") or actor.allows("interview")):
            raise BusinessError("forbidden", "Нет доступа к согласованиям и собеседованиям.", 403)
        return self.repository.my_tasks(actor)

    def hires(self, actor: Actor) -> list[dict]:
        """Показывает доступные карточки выхода без раскрытия анкет персоналу и IT."""
        if not any(actor.allows(key) for key in ("recruit", "onboard", "it_execute")):
            raise BusinessError("forbidden", "Нет доступа к новым сотрудникам.", 403)
        return self.repository.hires(actor)

    def reserve(self, actor: Actor) -> list[dict]:
        """HR работает с доступным кадровым резервом."""
        actor.require("recruit")
        return self.repository.reserve(actor)

    def candidate_processes(self, actor: Actor, candidate_id: str) -> dict:
        """Показывает разрешённые решения; финансовые процессы требуют отдельного права."""
        self.recruitment.candidate(actor, candidate_id)
        approvals = self.repository.approvals(candidate_id)
        if not actor.allows("view_salary"):
            approvals = [
                {**item, "payload_snapshot": {}}
                for item in approvals
                if item["kind"] not in ("shift", "salary", "offer")
            ]
        return {
            "approvals": approvals,
            "offer": self.repository.offer(candidate_id) if actor.allows("view_salary") else None,
            "hire": self.repository.hire(candidate_id),
        }

    @timed("approval_submit")
    def submit(self, actor: Actor, candidate_id: str, kind: str, values: dict) -> dict:
        """Проверяет блокеры, фиксирует маршрут и создаёт только один активный процесс типа."""
        actor.require("recruit" if kind not in ("probation",) else "onboard")
        with self.uow.transaction():
            candidate = self.recruitment.candidate(actor, candidate_id, lock=True)
            vacancy = self.recruitment.vacancy(actor, candidate["vacancy_id"], lock=True)
            if candidate["status"] in ("rejected", "reserve"):
                raise BusinessError(
                    "candidate_terminal", "Сначала верните кандидата в подбор.", 409
                )
            if any(
                item["kind"] == kind and item["status"] == "pending"
                for item in self.repository.approvals(candidate_id)
            ):
                raise BusinessError("approval_pending", "Такое согласование уже выполняется.", 409)
            vacancy["route"] = self.directory.resolve_route(vacancy["route"])
            route, payload = self._prepare(kind, actor, candidate, vacancy, values)
            self.directory.validate_assignees(route)
            result = self.repository.create_approval(candidate_id, kind, route, payload)
            if kind == "candidate":
                self.recruitment.save_candidate({"status": "approval"}, candidate_id)
                self.recruitment.save_vacancy({"status": "approval"}, vacancy["id"])
            elif kind == "offer":
                self.repository.save_offer(candidate_id, {"status": "approval"})
            self.jobs.enqueue(
                "approval_notice",
                {"approval_id": result["id"]},
                "approval-notice:" + result["id"],
                actor.id,
            )
            self.audit.record(
                actor.id,
                "approval_submitted",
                result["id"],
                vacancy["id"],
                "Начато согласование: " + kind,
            )
        return result

    def _prepare(
        self, kind: str, actor: Actor, candidate: dict, vacancy: dict, values: dict
    ) -> tuple[list[dict], dict]:
        """Собирает предметный payload и обязательные роли до создания процесса."""
        route = [step for step in vacancy["route"] if step.get("kind") != "interview"]
        if kind in ("candidate", "internship", "employment"):
            validate_route(vacancy["route"])
            blockers = approval_blockers(
                candidate,
                self.recruitment.related("interview", candidate["id"]),
                self.recruitment.related("opinion", candidate["id"]),
                vacancy["route"],
            )
            if blockers:
                raise BusinessError("approval_blockers", "; ".join(blockers), 409)
            if kind == "candidate" and candidate["status"] not in ("response", "interview"):
                raise BusinessError("candidate_state", "Кандидат уже прошёл согласование.", 409)
            if kind == "internship":
                start = date.fromisoformat(values["start_date"])
                end = date.fromisoformat(values["end_date"])
                if end < start or end - start > timedelta(days=60):
                    raise BusinessError("internship_dates", "Проверьте срок стажировки.")
                return validate_route(route), {
                    "start_date": str(start),
                    "end_date": str(end),
                    "tasks": values.get("tasks", ""),
                    "conditions": values.get("conditions", ""),
                }
            if kind == "employment":
                hire = self.repository.hire(candidate["id"])
                if (
                    not hire
                    or hire["status"] != "internship"
                    or date.fromisoformat(hire["internship_end"]) > self.clock().date()
                ):
                    raise BusinessError(
                        "internship_unfinished", "Стажировка ещё не завершена.", 409
                    )
            return validate_route(route), {
                "route_version": vacancy["route_version"],
                "questionnaire": candidate["questionnaire"],
                "screening_confirmed": candidate["screening_confirmed"],
            }
        if kind == "offer":
            actor.require("view_salary")
            offer = self.repository.offer(candidate["id"])
            if (
                not offer
                or not offer["data"]
                or offer["status"] != "draft"
                or candidate["status"] != "offer"
            ):
                raise BusinessError(
                    "offer_state",
                    "Для согласования нужен черновик оффера одобренного кандидата.",
                    409,
                )
            if offer["data"].get("salary_override"):
                route = [
                    {
                        "title": "Согласование отклонения зарплаты",
                        "role": "economist",
                        "kind": "approval",
                        "required": True,
                        "assignee_id": values.get("economist_id"),
                    }
                ] + [step for step in route if step.get("role") == "director"]
            else:
                route = [step for step in route if step.get("role") == "director"]
            return validate_route(route), offer["data"]
        if kind == "shift":
            actor.require("view_salary")
            if vacancy["employment_type"] != "shift":
                raise BusinessError("not_shift", "Вакансия не является вахтовой.")
            values = {**candidate.get("shift_budget", {}).get("inputs", {}), **values}
            calculation = shift_budget(values)
            route = [
                {
                    "title": title,
                    "role": role,
                    "kind": "approval",
                    "required": True,
                    "assignee_id": values.get(field),
                }
                for title, role, field in (
                    ("Бюджет вахты: экономист", "economist", "economist_id"),
                    ("Бюджет вахты: исполнительный директор", "executive", "executive_id"),
                )
            ]
            return validate_route(route, final_director=False), {
                "inputs": values,
                "calculation": calculation,
            }
        if kind == "probation":
            hire = self.repository.hire(candidate["id"])
            if (
                not hire
                or values.get("decision") not in ("passed", "terminated")
                or not str(values.get("comment", "")).strip()
            ):
                raise BusinessError(
                    "probation_decision",
                    "Выберите итог испытательного срока и укажите комментарий.",
                )
            return validate_route(route), {
                "decision": values["decision"],
                "comment": values["comment"],
            }
        raise BusinessError("approval_kind", "Неизвестный вид согласования.")

    def save_budget(self, actor: Actor, candidate_id: str, values: dict) -> dict:
        """Рассчитывает и сохраняет черновик вахтового бюджета без автоматического утверждения."""
        actor.require("recruit")
        actor.require("view_salary")
        data = {
            key: values[key]
            for key in (
                "start",
                "end",
                "hours",
                "rate",
                "tickets_in",
                "tickets_out",
                "housing",
                "allowances",
            )
            if key in values
        }
        result = {"inputs": data, "calculation": shift_budget(data)}
        with self.uow.transaction():
            candidate = self.recruitment.candidate(actor, candidate_id, lock=True)
            vacancy = self.recruitment.vacancy(actor, candidate["vacancy_id"])
            if vacancy["employment_type"] != "shift":
                raise BusinessError("not_shift", "Вакансия не является вахтовой.")
            if any(
                item["kind"] == "shift" and item["status"] == "pending"
                for item in self.repository.approvals(candidate_id)
            ):
                raise BusinessError(
                    "budget_pending", "Сначала завершите активное согласование бюджета.", 409
                )
            self.recruitment.save_candidate({"shift_budget": result}, candidate_id)
            self.audit.record(
                actor.id,
                "shift_budget_saved",
                candidate_id,
                candidate["vacancy_id"],
                "Пересчитан вахтовый бюджет через Decimal.",
            )
        return result

    @timed("approval_decide")
    def decide(
        self, actor: Actor, approval_id: str, step_id: str, decision: str, comment: str
    ) -> dict:
        """Принимает решение только от назначенного пользователя и только на текущем шаге."""
        actor.require("decide")
        if decision not in ("approved", "rejected", "reserve", "skip") or not comment.strip():
            raise BusinessError(
                "decision_comment", "Выберите решение и укажите обязательный комментарий."
            )
        with self.uow.transaction():
            initial = self.repository.approval(approval_id)
            candidate = self.recruitment.candidate(actor, initial["candidate_id"], lock=True)
            approval = self.repository.approval(approval_id, lock=True)
            step = next((item for item in approval["steps"] if item["id"] == step_id), None)
            if not step or step["assignee_id"] != actor.id:
                raise BusinessError(
                    "decision_assignee", "Нельзя принимать решение за другого пользователя.", 403
                )
            if approval["status"] != "pending" or step["status"] != "ready":
                raise BusinessError(
                    "decision_state", "Этот шаг не является текущим или уже решён.", 409
                )
            if step["role"] in ("director", "economist", "executive"):
                actor.require(step["role"])
            if decision == "skip" and step["required"]:
                raise BusinessError("required_step", "Обязательный шаг нельзя пропустить.", 409)
            now = self.clock()
            self.repository.update_step(
                step_id,
                {
                    "status": decision,
                    "comment": comment.strip(),
                    "decided_at": now,
                    "started_at": step["started_at"] or now,
                },
            )
            if decision in ("rejected", "reserve"):
                self.repository.update_approval(approval_id, decision)
                if approval["kind"] == "offer":
                    self.repository.save_offer(candidate["id"], {"status": "draft"})
                elif approval["kind"] in ("candidate", "internship", "employment"):
                    self.recruitment.save_candidate({"status": decision}, candidate["id"])
                    if decision == "reserve":
                        self.repository.save_reserve(
                            candidate["id"],
                            {
                                "original_vacancy_id": candidate["vacancy_id"],
                                "author_id": actor.id,
                                "comment": comment,
                                "active": True,
                            },
                        )
            else:
                following = next(
                    (item for item in approval["steps"] if item["order"] > step["order"]), None
                )
                if following:
                    self.repository.update_step(following["id"], {"status": "ready"})
                else:
                    self.repository.update_approval(approval_id, "approved")
                    self._approved(actor, candidate, approval)
            self.audit.record(
                actor.id,
                "approval_decided",
                step_id,
                candidate["vacancy_id"],
                "Принято решение по шагу согласования.",
                {"status": {"old": step["status"], "new": decision}},
            )
        return self.repository.approval(approval_id)

    def start_step(self, actor: Actor, approval_id: str, step_id: str) -> dict:
        """Фиксирует начало рассмотрения, после которого предыдущий голос нельзя отозвать."""
        actor.require("decide")
        with self.uow.transaction():
            approval = self.repository.approval(approval_id, lock=True)
            self.recruitment.candidate(actor, approval["candidate_id"])
            step = next((item for item in approval["steps"] if item["id"] == step_id), None)
            if not step or step["status"] != "ready" or step["assignee_id"] != actor.id:
                raise BusinessError("step_start", "Текущий шаг недоступен.", 409)
            self.repository.update_step(step_id, {"started_at": step["started_at"] or self.clock()})
        return self.repository.approval(approval_id)

    @timed("approval_revoke")
    def revoke(self, actor: Actor, approval_id: str, step_id: str, comment: str) -> dict:
        """Отзывает собственный голос до начала следующего шага и до предметных последствий финала."""
        actor.require("decide")
        if not comment.strip():
            raise BusinessError("revoke_comment", "Укажите причину отзыва.")
        with self.uow.transaction():
            initial = self.repository.approval(approval_id)
            candidate = self.recruitment.candidate(actor, initial["candidate_id"], lock=True)
            approval = self.repository.approval(approval_id, lock=True)
            step = next((item for item in approval["steps"] if item["id"] == step_id), None)
            if (
                not step
                or step["assignee_id"] != actor.id
                or step["status"] not in ("approved", "rejected", "reserve", "skip")
            ):
                raise BusinessError(
                    "revoke_state", "Нельзя отозвать чужой или незавершённый шаг.", 409
                )
            following = [item for item in approval["steps"] if item["order"] > step["order"]]
            if any(
                item["started_at"] or item["status"] not in ("waiting", "ready")
                for item in following
            ):
                raise BusinessError(
                    "next_started", "Следующий участник уже начал рассмотрение.", 409
                )
            if not following:
                offer = self.repository.offer(candidate["id"])
                if approval["kind"] in ("internship", "employment", "probation", "shift") or (
                    offer and offer["status"] not in ("draft", "approved")
                ):
                    raise BusinessError(
                        "downstream_started",
                        "После запуска связанного процесса финальное решение требует отдельного пересогласования.",
                        409,
                    )
                if approval["kind"] == "offer":
                    self.repository.save_offer(candidate["id"], {"status": "approval"})
                elif approval["kind"] == "candidate":
                    self.recruitment.save_candidate({"status": "approval"}, candidate["id"])
            for item in following:
                self.repository.update_step(item["id"], {"status": "waiting"})
            if approval["kind"] == "candidate":
                self.recruitment.save_candidate({"status": "approval"}, candidate["id"])
                self.repository.deactivate_reserve(candidate["id"])
            self.repository.update_step(
                step_id, {"status": "ready", "comment": "", "decided_at": None, "started_at": None}
            )
            self.repository.update_approval(approval_id, "pending")
            self.audit.record(
                actor.id,
                "approval_revoked",
                step_id,
                candidate["vacancy_id"],
                "Решение по шагу отозвано.",
                {"status": {"old": step["status"], "new": "ready"}},
            )
        return self.repository.approval(approval_id)

    def _approved(self, actor: Actor, candidate: dict, approval: dict) -> None:
        """Применяет финальное человеческое решение и ставит внешние эффекты в outbox."""
        kind, candidate_id = approval["kind"], candidate["id"]
        if kind in ("candidate", "employment"):
            self.recruitment.save_candidate({"status": "offer"}, candidate_id)
            self.recruitment.save_vacancy({"status": "offer"}, candidate["vacancy_id"])
            self.repository.save_offer(candidate_id, {"status": "draft"})
        elif kind == "offer":
            self.repository.save_offer(candidate_id, {"status": "approved"})
        elif kind == "internship":
            payload = approval["payload_snapshot"]
            self._create_hire(
                candidate,
                date.fromisoformat(payload["start_date"]),
                date.fromisoformat(payload["end_date"]),
                payload.get("tasks", ""),
            )
        elif kind == "probation":
            payload = approval["payload_snapshot"]
            hire = self.repository.save_hire(
                candidate_id, {"status": payload["decision"], "final_comment": payload["comment"]}
            )
            self.repository.personnel_event(
                hire["id"], payload["decision"], {"date": str(self.clock().date())}
            )
        elif kind == "shift":
            self.jobs.enqueue(
                "shift_notice",
                {"approval_id": approval["id"]},
                "shift-approved:" + approval["id"],
                actor.id,
            )

    @timed("offer_save")
    def save_offer(self, actor: Actor, candidate_id: str, values: dict) -> dict:
        """Подставляет матрицу и явно помечает каждое отклонение для экономиста."""
        actor.require("recruit")
        actor.require("view_salary")
        with self.uow.transaction():
            candidate = self.recruitment.candidate(actor, candidate_id, lock=True)
            vacancy = self.recruitment.vacancy(actor, candidate["vacancy_id"])
            offer = self.repository.offer(candidate_id)
            if candidate["status"] != "offer" or not offer or offer["status"] != "draft":
                raise BusinessError(
                    "offer_state",
                    "Редактирование доступно после утверждения кандидата и до отправки оффера на согласование.",
                    409,
                )
            data = {
                key: values.get(key, "")
                for key in (
                    "manager",
                    "manager_genitive",
                    "manager_phone",
                    "office",
                    "schedule",
                    "start_date",
                    "category",
                    "work_mode",
                    "summary",
                    "template_id",
                )
            }
            date.fromisoformat(data["start_date"])
            matrix = vacancy["profile"].get("salary_matrix", [])
            row = next(
                (item for item in matrix if str(item.get("category")) == str(data["category"])), {}
            )
            prefix = "remote" if data["work_mode"] == "remote" else "onsite"
            baseline = [row.get(prefix + "_probation"), row.get(prefix + "_after")]
            salary = [
                money(values.get(key, baseline[index] or 0))
                for index, key in enumerate(("salary_probation", "salary_after"))
            ]
            data.update(
                title=vacancy["title"],
                unit=vacancy["unit_name"],
                full_name=candidate["full_name"],
                salary_probation=str(salary[0]),
                salary_after=str(salary[1]),
                salary_override=not all(
                    value is not None and money(value) == salary[index]
                    for index, value in enumerate(baseline)
                ),
                matrix_snapshot=row,
            )
            if not values.get("summary_confirmed"):
                raise BusinessError(
                    "summary_confirm", "Подтвердите фактическую сводку анкеты и оценок."
                )
            data["summary_confirmed"] = True
            result = self.repository.save_offer(candidate_id, {"data": data})
            self.audit.record(
                actor.id,
                "offer_saved",
                result["id"],
                candidate["vacancy_id"],
                "Сохранены условия оффера; отклонение зарплаты: " + str(data["salary_override"]),
            )
        return result

    @timed("offer_sign")
    def sign_offer(self, actor: Actor, candidate_id: str, document_id: str | None = None) -> dict:
        """Атомарно создаёт выход, IT-заявку и чек-лист; повтор не создаёт дублей."""
        actor.require("recruit")
        with self.uow.transaction():
            candidate = self.recruitment.candidate(actor, candidate_id, lock=True)
            offer = self.repository.offer(candidate_id)
            if not offer or offer["status"] not in ("sent", "signed"):
                raise BusinessError(
                    "offer_not_sent",
                    "Сначала дождитесь подтверждённой отправки согласованного оффера.",
                    409,
                )
            if offer["status"] == "signed":
                return self.repository.hire(candidate_id)
            if document_id:
                document = self.jobs.document(document_id)
                if document["candidate_id"] != candidate_id or document["kind"] != "signed_offer":
                    raise BusinessError(
                        "signed_document", "Приложен чужой документ или неверный тип."
                    )
            self.repository.save_offer(
                candidate_id,
                {"status": "signed", "signed_at": self.clock(), "signed_document_id": document_id},
            )
            result = self._create_hire(candidate, date.fromisoformat(offer["data"]["start_date"]))
            self.recruitment.save_candidate({"status": "start"}, candidate_id)
            self.audit.record(
                actor.id,
                "offer_signed",
                offer["id"],
                candidate["vacancy_id"],
                "HR зафиксировал подписание оффера.",
            )
        return result

    def _create_hire(
        self, candidate: dict, start: date, internship_end: date | None = None, tasks: str = ""
    ) -> dict:
        """Создаёт карточку и согласованный набор поручений без перезаписи существующих отметок."""
        vacancy = self.recruitment.vacancy(
            Actor(candidate.get("screening_checked_by_id") or "", admin=True),
            candidate["vacancy_id"],
        )
        previous = self.repository.hire(candidate["id"])
        values = {
            "start_date": start,
            "probation_end": start + relativedelta(months=3),
            "internship_end": internship_end,
            "status": "internship" if internship_end else "preboarding",
            "tasks": tasks,
            "manager_id": self.directory.repository.user_for_employee(
                vacancy["customer_employee_id"]
            )
            if vacancy["customer_employee_id"]
            else vacancy["customer_id"],
        }
        hire = self.repository.save_hire(candidate["id"], values) if not previous else previous
        if not hire["it_request"]:
            self.repository.it_request(
                hire["id"],
                {"data": {**vacancy["it_template"], "start_date": str(start)}, "status": "draft"},
            )
        defaults = [
            ("it", "IT-заявка выполнена", "before", -1),
            ("workplace", "Подготовить рабочее место", "before", -1),
            ("mentor", "Назначить наставника", "before", -1),
            ("welcome", "Отправить приветственное письмо", "before", -1),
            ("pass", "Пропуск СКУД", "day", 0),
            ("access", "Передать доступы и SIM", "day", 0),
            ("tour", "Знакомство с офисом / производством", "day", 0),
            ("contract", "Оформить договор", "after", 1),
            ("briefing", "Вводные инструктажи", "after", 1),
        ]
        if vacancy["employment_type"] == "shift":
            defaults += [
                ("tickets", "Подготовить билеты", "before", -3),
                ("housing", "Подготовить жильё", "before", -3),
                ("medical", "Организовать медосмотр", "before", -2),
            ]
        configured = vacancy["profile"].get("checklist", [])
        items = configured or [
            {"key": key, "title": title, "phase": phase, "offset": offset}
            for key, title, phase, offset in defaults
        ]
        for item in items:
            self.repository.checklist(
                hire["id"],
                {
                    "key": item["key"],
                    "title": item["title"],
                    "phase": item.get("phase", "before"),
                    "deadline": start + timedelta(days=int(item.get("offset", 0))),
                    "assignee_id": item.get("assignee_id") or vacancy["hr_id"],
                },
            )
        self.repository.personnel_event(
            hire["id"], "internship" if internship_end else "hire", {"date": str(start)}
        )
        return self.repository.hire(candidate["id"])

    @timed("onboarding_update")
    def update_hire(self, actor: Actor, candidate_id: str, values: dict) -> dict:
        """Изменяет даты, наставника и поручения с обязательной записью в истории."""
        self._require_onboarding(actor)
        with self.uow.transaction():
            candidate = self.recruitment.candidate(actor, candidate_id, lock=True)
            hire = self.repository.hire(candidate_id)
            if not hire:
                raise BusinessError("hire_missing", "Карточка выхода не создана.", 404)
            data = {
                key: values[key]
                for key in ("mentor_id", "manager_id", "probation_end", "internship_end", "tasks")
                if key in values
            }
            for key in ("mentor_id", "manager_id", "internship_end"):
                if key in data and not data[key]:
                    data[key] = None
            for key in ("probation_end", "internship_end"):
                if data.get(key) and date.fromisoformat(data[key]) < date.fromisoformat(
                    hire["start_date"]
                ):
                    raise BusinessError("hire_dates", "Дата окончания не может быть раньше выхода.")
            for key in ("mentor_id", "manager_id"):
                if data.get(key) and not any(
                    user["id"] == data[key] for user in self.directory.repository.users()
                ):
                    raise BusinessError("hire_assignee", "Ответственный неактивен.")
            result = self.repository.save_hire(candidate_id, data)
            self.audit.record(
                actor.id,
                "hire_updated",
                hire["id"],
                candidate["vacancy_id"],
                "Изменены параметры выхода / испытательного срока.",
            )
        return result

    def complete_checklist(self, actor: Actor, candidate_id: str, item_id: str) -> dict:
        """Отмечает поручение; IT-пункт связан с фактическим исполнением заявки."""
        self._require_onboarding(actor)
        with self.uow.transaction():
            candidate = self.recruitment.candidate(actor, candidate_id, lock=True)
            hire = self.repository.hire(candidate_id)
            item = next(
                (row for row in (hire or {}).get("checklist", []) if row["id"] == item_id), None
            )
            if not item or (
                item["assignee_id"] not in (None, actor.id) and not actor.allows("recruit")
            ):
                raise BusinessError(
                    "checklist_assignee", "Пункт недоступен текущему пользователю.", 403
                )
            if item["key"] == "it" and (
                not hire["it_request"] or hire["it_request"]["status"] != "completed"
            ):
                raise BusinessError("it_pending", "IT-заявка ещё не выполнена.", 409)
            self.repository.checklist(
                hire["id"], {"completed_at": self.clock(), "completed_by_id": actor.id}, item_id
            )
            self.audit.record(
                actor.id,
                "checklist_completed",
                item_id,
                candidate["vacancy_id"],
                "Выполнен пункт: " + item["title"],
            )
        return self.repository.hire(candidate_id)

    @timed("it_request_update")
    def it_action(self, actor: Actor, candidate_id: str, action: str, data: dict) -> dict:
        """HR отправляет заявку; IT отмечает исполнение без получения анкеты кандидата."""
        if action == "complete":
            actor.require("it_execute")
        else:
            actor.require("recruit")
        with self.uow.transaction():
            if action != "complete":
                self.recruitment.candidate(actor, candidate_id, lock=True)
            hire = self.repository.hire(candidate_id)
            if not hire or not hire["it_request"]:
                raise BusinessError("it_missing", "IT-заявка не создана.", 404)
            previous = hire["it_request"]
            if action == "complete":
                if previous["status"] not in ("sent", "completed"):
                    raise BusinessError("it_state", "Заявка ещё не отправлена в IT.", 409)
                result = self.repository.it_request(
                    hire["id"], {"status": "completed", "completed_by_id": actor.id}
                )
                for item in hire["checklist"]:
                    if item["key"] == "it":
                        self.repository.checklist(
                            hire["id"],
                            {"completed_at": self.clock(), "completed_by_id": actor.id},
                            item["id"],
                        )
            elif previous["status"] == "draft" and action in ("save", "send"):
                result = self.repository.it_request(
                    hire["id"],
                    {
                        "data": {**previous["data"], **data},
                        "status": "sent" if action == "send" else "draft",
                    },
                )
            else:
                raise BusinessError("it_state", "Отправленную заявку нельзя редактировать.", 409)
            self.audit.record(
                actor.id, "it_" + action, result["id"], description="Изменён статус IT-заявки."
            )
        return result

    def _require_onboarding(self, actor: Actor) -> None:
        """Разрешает организационные поручения HR и кадровому специалисту."""
        if not (actor.allows("onboard") or actor.allows("recruit")):
            raise BusinessError("forbidden", "Нет права вести онбординг.", 403)

    def mark_frd(self, actor: Actor, candidate_id: str, comment: str) -> dict:
        """Сохраняет недельную отметку ФРД с автором; повтор обновляет ту же неделю без дублей."""
        self._require_onboarding(actor)
        if not comment.strip():
            raise BusinessError("frd_comment", "Укажите результат проверки ФРД.")
        with self.uow.transaction():
            candidate = self.recruitment.candidate(actor, candidate_id, lock=True)
            hire = self.repository.hire(candidate_id)
            if not hire or hire["status"] not in ("working", "preboarding", "internship"):
                raise BusinessError(
                    "frd_state", "Испытательный срок или стажировка завершены.", 409
                )
            year, week, _ = self.clock().date().isocalendar()
            frd = {
                **hire["frd"],
                f"{year}-W{week:02}": {
                    "comment": comment.strip(),
                    "author_id": actor.id,
                    "recorded_at": self.clock().isoformat(),
                },
            }
            result = self.repository.save_hire(candidate_id, {"frd": frd})
            self.audit.record(
                actor.id,
                "frd_recorded",
                hire["id"],
                candidate["vacancy_id"],
                "Сохранена недельная отметка ФРД.",
            )
        return result

    def assign_checklist(self, actor: Actor, candidate_id: str, item_id: str, values: dict) -> dict:
        """Меняет ответственного и срок незавершённого поручения с записью в истории."""
        self._require_onboarding(actor)
        with self.uow.transaction():
            candidate = self.recruitment.candidate(actor, candidate_id, lock=True)
            hire = self.repository.hire(candidate_id)
            item = next(
                (row for row in (hire or {}).get("checklist", []) if row["id"] == item_id), None
            )
            if not item or item["completed_at"]:
                raise BusinessError(
                    "checklist_state", "Можно менять только незавершённый пункт.", 409
                )
            assignee = values.get("assignee_id") or None
            if assignee and not any(
                user["id"] == assignee for user in self.directory.repository.users()
            ):
                raise BusinessError("hire_assignee", "Ответственный неактивен.")
            deadline = date.fromisoformat(values["deadline"])
            self.repository.checklist(
                hire["id"], {"assignee_id": assignee, "deadline": deadline}, item_id
            )
            self.audit.record(
                actor.id,
                "checklist_assigned",
                item_id,
                candidate["vacancy_id"],
                "Изменены ответственный и срок поручения.",
            )
        return self.repository.hire(candidate_id)

    def reserve_action(
        self,
        actor: Actor,
        candidate_id: str,
        action: str,
        comment: str,
        vacancy_id: str | None = None,
    ) -> dict:
        """Человек переводит в резерв/отказывает; возврат не уничтожает прежние документы и решения."""
        actor.require("recruit")
        if not comment.strip():
            raise BusinessError("reserve_comment", "Укажите комментарий к решению.")
        with self.uow.transaction():
            candidate = self.recruitment.candidate(actor, candidate_id, lock=True)
            if action in ("reserve", "reject"):
                if candidate["status"] == "start":
                    raise BusinessError(
                        "already_hired",
                        "Для вышедшего сотрудника используется кадровое решение.",
                        409,
                    )
                if any(
                    row["status"] == "pending" for row in self.repository.approvals(candidate_id)
                ):
                    raise BusinessError(
                        "approval_pending",
                        "Завершите активное согласование через назначенного участника.",
                        409,
                    )
                result = self.recruitment.save_candidate(
                    {"status": "reserve" if action == "reserve" else "rejected"}, candidate_id
                )
                if action == "reserve":
                    self.repository.save_reserve(
                        candidate_id,
                        {
                            "original_vacancy_id": candidate["vacancy_id"],
                            "author_id": actor.id,
                            "comment": comment,
                            "active": True,
                        },
                    )
            elif action in ("return", "exclude") and candidate["status"] == "reserve":
                self.repository.save_reserve(candidate_id, {"active": False})
                if action == "return" and vacancy_id and vacancy_id != candidate["vacancy_id"]:
                    vacancy = self.recruitment.vacancy(actor, vacancy_id)
                    if vacancy["status"] == "closed":
                        raise BusinessError("vacancy_closed", "Выбранная вакансия закрыта.")
                    result = self.recruitment.save_candidate(
                        {
                            key: candidate[key]
                            for key in (
                                "full_name",
                                "email",
                                "phone",
                                "questionnaire",
                                "confirmed_fields",
                            )
                        }
                        | {"vacancy_id": vacancy_id}
                    )
                else:
                    result = self.recruitment.save_candidate(
                        {"status": "interview" if action == "return" else "rejected"}, candidate_id
                    )
            else:
                raise BusinessError(
                    "reserve_action", "Действие недоступно в текущем состоянии.", 409
                )
            self.audit.record(
                actor.id, "reserve_" + action, candidate_id, candidate["vacancy_id"], comment
            )
        return result

    def erase_candidate(self, actor: Actor, candidate_id: str, confirmation: str) -> dict:
        """Обезличивает данные по подтверждённому запросу; очистка backups ограничена сроком 30 дней."""
        actor.require("erase_candidate")
        if confirmation != "УДАЛИТЬ":
            raise BusinessError("erase_confirm", "Для удаления введите УДАЛИТЬ.")
        with self.uow.transaction():
            candidate = self.recruitment.candidate(actor, candidate_id, lock=True)
            paths = self.repository.erase(candidate_id)
            for path in paths:
                self.jobs.enqueue(
                    "delete_file",
                    {"path": path},
                    "erase:" + str(candidate_id) + ":" + str(len(path)) + ":" + path[-40:],
                    actor.id,
                )
            self.audit.record(
                actor.id,
                "candidate_erased",
                candidate_id,
                candidate["vacancy_id"],
                "Персональные данные удалены по уполномоченному запросу.",
            )
        return {"erased": True, "backup_expiry_days": 30}
