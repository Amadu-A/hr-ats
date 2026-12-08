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
from domain.vacancy import PAY_FIELDS, vacancy_changes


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
        if kind == "routes":
            return [
                {
                    **r,
                    "kind": "routes",
                    "data": {"route": r["route"]},
                    "version": r["route_version"],
                }
                for r in self.list(actor, "positions")
            ]
        rows = self.repository.list(kind)
        if kind == "units":
            lookup = {r["id"]: r for r in rows}
            for row in rows:
                names, seen, node = [], set(), row
                while node and node["id"] not in seen:
                    seen.add(node["id"])
                    names.append(node["name"])
                    node = lookup.get(node["parent_id"])
                row["path"] = " / ".join(reversed(names))
                row["parent_path"] = " / ".join(reversed(names[1:]))
        if kind == "positions" and not actor.allows("view_salary"):
            for row in rows:
                row["profile"] = {k: v for k, v in row["profile"].items() if k not in PAY_FIELDS}
        return rows

    def choices(self, actor: Actor) -> dict:
        """Список для формы вакансии, доступный только уполномоченному создателю."""
        actor.require("request_vacancy")
        result = {kind: self.repository.list(kind) for kind in ("units", "positions", "employees")}
        for kind, rows in result.items():
            authoritative = any(r["external_key"].startswith("onec:") for r in rows)
            result[kind] = [
                r
                for r in rows
                if r["active"] and not (authoritative and r["external_key"].startswith("org:"))
            ]
        result["preliminary"] = any(r["external_key"].startswith("org:") for r in result["units"])
        names = {r["id"]: r for r in result["units"]}
        for row in result["units"]:
            path, seen, current = [], set(), row
            while current and current["id"] not in seen:
                path.append(current["name"])
                seen.add(current["id"])
                current = names.get(current["parent_id"])
            row["path"] = " / ".join(reversed(path))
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
            {key: user[key] for key in ("id", "name", "permissions", "admin", "employee_id")}
            for user in self.repository.users()
        ]

    def resolve_route(self, route):
        """Разрешает только явную связь сотрудника с активной учётной записью."""
        if not any(s.get("employee_id") and not s.get("assignee_id") for s in route):
            return route
        linked = {r["employee_id"]: r["id"] for r in self.repository.users() if r["employee_id"]}
        return [
            {
                **step,
                "assignee_id": step.get("assignee_id") or linked.get(step.get("employee_id")) or "",
            }
            for step in route
        ]

    def validate_assignees(self, route: list[dict], *, template=False) -> None:
        """Проверяет активность и полномочия каждого указанного исполнителя."""
        users = {user["id"]: user for user in self.repository.users()}
        for step in route:
            if template and not step.get("assignee_id"):
                if step.get("employee_id"):
                    self.repository.get("employees", step["employee_id"])
                continue
            user = users.get(str(step.get("assignee_id")))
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
        if kind == "routes":
            position_id = values.get("position_id") or pk
            if not position_id:
                raise BusinessError(
                    "route_position", "Выберите должность, которой принадлежит маршрут."
                )
            return self.save(
                actor,
                "positions",
                {"route": values.get("data", values).get("route", [])},
                position_id,
            )
        validate_template(kind, values)
        allowed = {
            "units": {"name", "parent_id", "manager_id", "external_key"},
            "positions": {"name", "unit_id", "external_key", "profile", "route", "employment_type"},
            "employees": {"full_name", "unit_id", "position_id", "email", "phone", "external_key"},
        }.get(kind, {"name", "data", "active"})
        data = {key: value for key, value in values.items() if key in allowed}
        if str(data.get("external_key", "")).startswith("onec:"):
            raise BusinessError("onec_owned", "Внешние ключи 1С назначаются при синхронизации.")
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
                    validate_route(data["route"], template=True)
                    self.validate_assignees(data["route"], template=True)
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
            if pk and kind in ("employees", "positions", "units"):
                original = self.repository.get(kind, pk)
                if original["external_key"].startswith("onec:") and any(
                    original.get(k) != v
                    for k, v in data.items()
                    if k not in {"profile", "route", "employment_type"}
                ):
                    raise BusinessError("onec_owned", "Эти кадровые поля обновляются из 1С.")
            previous = self.repository.get(kind, pk, lock=True) if pk else {}
            if (
                pk
                and kind == "positions"
                and "route" in data
                and data["route"] != previous["route"]
            ):
                data["route_version"] = previous["route_version"] + 1
            if kind == "positions" and "profile" in data:
                if not actor.allows("view_salary") and PAY_FIELDS.intersection(data["profile"]):
                    raise BusinessError("salary_forbidden", "Нет доступа к условиям оплаты.", 403)
                data["profile"] = {**previous.get("profile", {}), **data["profile"]}
            changes = {
                k: {"old": previous.get(k), "new": v}
                for k, v in data.items()
                if k in {"name", "parent_id", "manager_id", "unit_id", "position_id", "active"}
                and previous.get(k) != v
            }
            if kind == "positions" and pk:
                changes.update(
                    vacancy_changes(
                        previous, {k: v for k, v in data.items() if k in ("route", "profile")}
                    )
                )
            if pk and all(previous.get(k) == v for k, v in data.items()):
                return (
                    previous
                    if actor.allows("view_salary") or kind != "positions"
                    else {
                        **previous,
                        "profile": {
                            k: v for k, v in previous["profile"].items() if k not in PAY_FIELDS
                        },
                    }
                )
            result = self.repository.save(kind, data, pk)
            self.audit.record(
                actor.id,
                "directory_save",
                result["id"],
                description="Изменён справочник: " + kind,
                changes=changes,
            )
            if kind == "positions" and not actor.allows("view_salary"):
                result["profile"] = {
                    k: v for k, v in result["profile"].items() if k not in PAY_FIELDS
                }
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
                if values["external_key"].startswith("onec:"):
                    raise BusinessError(
                        "onec_owned", "Записи 1С обновляются через кадровый снимок."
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
