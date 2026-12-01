# src/application/directory.py
"""Справочники и воспроизводимый импорт с предварительным просмотром и защитой ручных правок."""

from __future__ import annotations

import hashlib
import json
from uuid import uuid4

from core.timing import timed
from domain.common import Actor, BusinessError
from domain.directory import DIRECTORY_LABELS, validate_template
from domain.recruitment import validate_route


def fingerprint(values: dict) -> str:
    """Вычисляет контрольную сумму значимых полей импорта без служебных UUID."""
    data = {key: value for key, value in values.items() if key not in ("id", "import_hash")}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class DirectoryService:
    """Проверяет ссылки, циклы и версии до обращения к persistence-порту."""

    def __init__(self, repository, uow, audit, reader=None):
        """Получает repository и атомарность через composition root."""
        self.repository, self.uow, self.audit = repository, uow, audit
        self.reader = reader

    def list(self, actor: Actor, kind: str) -> list[dict]:
        """Ограничивает зарплатные справочники отдельным разрешением."""
        actor.require("manage_directory")
        if kind in ("salary", "shift_rates"):
            actor.require("view_salary")
        return self.repository.list(kind)

    def choices(self, actor: Actor) -> dict:
        """Список для формы вакансии, доступный только уполномоченному создателю."""
        actor.require("request_vacancy")
        result = {kind: self.repository.list(kind) for kind in ("units", "positions", "employees")}
        result["employees"] = [
            {key: item[key] for key in ("id", "full_name", "unit_id", "position_id")}
            for item in result["employees"]
        ]
        if not actor.allows("view_salary"):
            result["positions"] = [
                {
                    **item,
                    "profile": {
                        key: value
                        for key, value in item["profile"].items()
                        if key not in ("salary", "salary_matrix", "ktu", "overtime", "shift_rates")
                    },
                }
                for item in result["positions"]
            ]
        return result

    def assignees(self, actor: Actor) -> list[dict]:
        """Выдаёт имена активных пользователей для назначений и отображения авторства."""
        if not any(
            actor.allows(key)
            for key in (
                "recruit",
                "edit_profile",
                "interview",
                "decide",
                "onboard",
                "manage_directory",
            )
        ):
            raise BusinessError("forbidden", "Нет доступа к списку ответственных.", 403)
        return [
            {key: user[key] for key in ("id", "name", "permissions", "admin")}
            for user in self.repository.users()
        ]

    def validate_assignees(self, route: list[dict]) -> None:
        """Проверяет активность и полномочия каждого указанного исполнителя."""
        users = {user["id"]: user for user in self.repository.users()}
        for step in route:
            user = users.get(str(step["assignee_id"]))
            permission = (
                step["role"]
                if step.get("role") in ("director", "economist", "executive")
                else "interview"
                if step.get("kind") == "interview"
                else "decide"
            )
            if not user or not (user["admin"] or permission in user["permissions"]):
                raise BusinessError(
                    "assignee_permission",
                    "Ответственный неактивен или не имеет права выполнить выбранный шаг.",
                )

    @timed("directory_save")
    def save(self, actor: Actor, kind: str, values: dict, pk: str | None = None) -> dict:
        """Проверяет справочник и сохраняет его без ретроактивного изменения вакансий."""
        actor.require("manage_directory")
        validate_template(kind, values)
        allowed = {
            "units": {"name", "parent_id", "manager_id", "external_key"},
            "positions": {"name", "unit_id", "external_key", "profile", "route", "employment_type"},
            "employees": {"full_name", "unit_id", "position_id", "email", "phone", "external_key"},
        }.get(kind, {"name", "data", "active"})
        data = {key: value for key, value in values.items() if key in allowed}
        if kind in ("units", "positions", "employees") and not pk:
            data.setdefault("external_key", f"manual:{uuid4()}")
        with self.uow.transaction():
            if kind == "units" and data.get("parent_id"):
                current, seen = data["parent_id"], {pk}
                while current:
                    if current in seen:
                        raise BusinessError(
                            "unit_cycle", "Подразделение не может подчиняться само себе."
                        )
                    seen.add(current)
                    current = self.repository.get("units", current)["parent_id"]
            if kind == "positions":
                self.repository.get(
                    "units", data.get("unit_id") or self.repository.get(kind, pk)["unit_id"]
                )
                if data.get("route"):
                    validate_route(data["route"])
                    self.validate_assignees(data["route"])
            if kind == "employees" and data.get("position_id"):
                position = self.repository.get("positions", data["position_id"])
                unit_id = data.get("unit_id") or self.repository.get(kind, pk)["unit_id"]
                if position["unit_id"] != unit_id:
                    raise BusinessError(
                        "employee_unit",
                        "Должность сотрудника не относится к выбранному подразделению.",
                    )
            if kind in ("salary", "shift_rates"):
                actor.require("view_salary")
            if kind == "routes":
                self.validate_assignees(data.get("data", {}).get("route", []))
            result = self.repository.save(kind, data, pk)
            self.audit.record(
                actor.id, "directory_save", result["id"], description="Изменён справочник: " + kind
            )
        return result

    @timed("organization_import")
    def import_rows(
        self, actor: Actor, rows: list[dict], *, apply: bool = False, overwrite: bool = False
    ) -> dict:
        """Импортирует нормализованные строки; неоднозначность и ручные правки не теряются."""
        actor.require("manage_directory")
        if len(rows) > 10000:
            raise BusinessError("import_limit", "В одном импорте допускается не более 10000 строк.")
        report = {
            "created": 0,
            "updated": 0,
            "skipped": 0,
            "conflicts": [],
            "preview": [],
            "managers_assigned": 0,
        }
        resolved = {
            kind: {
                item["external_key"]: item
                for item in self.repository.list(kind)
                if item.get("external_key")
            }
            for kind in DIRECTORY_LABELS
        }
        managers = []
        with self.uow.transaction():
            for index, row in enumerate(rows, 1):
                if not isinstance(row, dict) or not isinstance(row.get("values"), dict):
                    raise BusinessError(
                        "import_format", f"Строка {index}: ожидается объект значений."
                    )
                kind, values = row.get("kind"), dict(row.get("values", {}))
                if kind not in resolved or not values.get("external_key"):
                    raise BusinessError(
                        "import_format", f"Строка {index}: нужен тип и внешний ключ."
                    )
                allowed = {
                    "units": {
                        "external_key",
                        "name",
                        "parent_key",
                        "parent_id",
                        "manager_key",
                        "manager_id",
                    },
                    "positions": {
                        "external_key",
                        "name",
                        "unit_key",
                        "unit_id",
                        "profile",
                        "route",
                        "employment_type",
                    },
                    "employees": {
                        "external_key",
                        "full_name",
                        "unit_key",
                        "unit_id",
                        "position_key",
                        "position_id",
                        "email",
                        "phone",
                    },
                }.get(kind, {"external_key", "name", "data", "active"})
                if set(values) - allowed:
                    raise BusinessError(
                        "import_fields", f"Строка {index}: служебные и неизвестные поля запрещены."
                    )
                if not isinstance(values["external_key"], str) or len(values["external_key"]) > 250:
                    raise BusinessError(
                        "import_key",
                        f"Строка {index}: нужен текстовый внешний ключ до 250 символов.",
                    )
                if values.get("manager_key"):
                    managers.append((values["external_key"], values.pop("manager_key")))
                validate_template(kind, values)
                if kind in ("salary", "shift_rates"):
                    actor.require("view_salary")
                if kind == "routes":
                    self.validate_assignees(values.get("data", {}).get("route", []))
                if kind == "positions" and values.get("route"):
                    self.validate_assignees(values["route"])
                for field, reference_kind in (
                    ("parent_key", "units"),
                    ("unit_key", "units"),
                    ("position_key", "positions"),
                ):
                    if values.get(field):
                        reference = resolved[reference_kind].get(values.pop(field))
                        if not reference:
                            raise BusinessError(
                                "import_reference",
                                f"Строка {index}: родитель или должность не найдены; проверьте порядок строк.",
                            )
                        values[field.removesuffix("_key") + "_id"] = reference["id"]
                existing = resolved[kind].get(values["external_key"])
                units_by_id = {item["id"]: item for item in resolved["units"].values()}
                for field in ("unit_id", "parent_id"):
                    if values.get(field) and values[field] not in units_by_id:
                        raise BusinessError(
                            "import_reference", f"Строка {index}: подразделение не найдено."
                        )
                if kind == "employees" and values.get("position_id"):
                    position = next(
                        (
                            item
                            for item in resolved["positions"].values()
                            if item["id"] == values["position_id"]
                        ),
                        None,
                    )
                    if not position or position.get("unit_id") != values.get("unit_id"):
                        raise BusinessError(
                            "import_reference",
                            f"Строка {index}: должность не соответствует подразделению.",
                        )
                if existing:
                    current = {key: existing.get(key) for key in values}
                    if fingerprint(current) == fingerprint(values):
                        report["skipped"] += 1
                        continue
                    if not overwrite:
                        report["conflicts"].append(
                            {
                                "row": index,
                                "key": values["external_key"],
                                "reason": "Изменённая запись требует подтверждения перезаписи",
                            }
                        )
                        continue
                values["import_hash"] = fingerprint(values)
                preview = {"id": existing["id"] if existing else str(uuid4()), **values}
                if apply:
                    preview = self.repository.save(
                        kind, values, existing["id"] if existing else None
                    )
                resolved[kind][values["external_key"]] = preview
                report["updated" if existing else "created"] += 1
                report["preview"].append({"kind": kind, **preview})
            parents = {item["id"]: item.get("parent_id") for item in resolved["units"].values()}
            for unit_id in parents:
                current, seen = unit_id, set()
                while current:
                    if current in seen:
                        raise BusinessError(
                            "unit_cycle", "Импорт создаёт цикл подразделений; изменения отменены."
                        )
                    seen.add(current)
                    current = parents.get(current)
            for unit_key, employee_key in managers:
                unit, employee = (
                    resolved["units"].get(unit_key),
                    resolved["employees"].get(employee_key),
                )
                if (
                    unit
                    and employee
                    and (
                        not unit.get("manager_id")
                        or unit["manager_id"] == employee["id"]
                        or overwrite
                    )
                ):
                    if apply and unit.get("manager_id") != employee["id"]:
                        self.repository.save("units", {"manager_id": employee["id"]}, unit["id"])
                        report["managers_assigned"] += 1
            if apply:
                self.audit.record(
                    actor.id,
                    "organization_import",
                    "organization",
                    description=f"Создано {report['created']}; обновлено {report['updated']}; пропущено {report['skipped']}",
                )
        report["applied"] = apply
        return report

    def import_file(
        self, actor: Actor, content: bytes, name: str, apply: bool = False, overwrite: bool = False
    ) -> dict:
        """Проверяет доступ до разбора локального файла и возвращает честный preview/apply отчёт."""
        actor.require("manage_directory")
        if len(content) > 10 * 1024 * 1024:
            raise BusinessError("import_size", "Файл справочника должен быть меньше 10 МБ.")
        source = self.reader.read(content, name)
        result = self.import_rows(actor, source["rows"], apply=apply, overwrite=overwrite)
        return {
            **result,
            "ambiguities": source.get("ambiguous", []),
            "source_notes": source.get("source", ""),
        }
