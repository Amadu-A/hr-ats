# src/application/organization.py
"""Контракт полного кадрового снимка 1С и применение после проверки оператором."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, ValidationError

from domain.common import BusinessError

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]


class DepartmentData(BaseModel):
    """Подразделение с независимыми ссылками на родителя и руководителя."""

    id: UUID
    name: Name
    parent_id: UUID | None
    manager_id: UUID | None


class PositionData(BaseModel):
    """Назначение должности в конкретном подразделении."""

    id: UUID
    name: Name
    department_id: UUID


class EmployeeData(BaseModel):
    """Кадровые данные сотрудника без учётных записей и прав ATS."""

    id: UUID
    full_name: Name
    department_id: UUID
    position_id: UUID
    is_active: StrictBool
    full_name_genitive: str | None = Field(None, max_length=250)
    email: str | None = Field(None, max_length=254)
    phone: str | None = Field(None, max_length=80)
    internal_phone: str | None = Field(None, max_length=80)


class OrganizationSnapshot(BaseModel):
    """Все три коллекции обязательны и проверяются до любой записи."""

    model_config = ConfigDict(hide_input_in_errors=True)
    departments: list[DepartmentData] = Field(min_length=1, max_length=10000)
    positions: list[PositionData] = Field(min_length=1, max_length=30000)
    employees: list[EmployeeData] = Field(min_length=1, max_length=50000)

    @classmethod
    def parse(cls, content: bytes):
        """Возвращает безопасную диагностику номера строки без значений кадровых полей."""
        try:
            snapshot = cls.model_validate_json(content)
        except ValidationError as exc:
            location = ".".join(map(str, exc.errors(include_input=False)[0]["loc"]))
            raise BusinessError(
                "onec_format", f"Некорректный полный снимок 1С. Поле {location or 'JSON'}."
            ) from None
        snapshot.check_links()
        return snapshot

    def check_links(self):
        """Проверяет GUID, составные ключи, отсутствие циклов и целостность ссылок."""
        parents = {row.id: row.parent_id for row in self.departments}
        assignments = {(row.id, row.department_id) for row in self.positions}
        people = {row.id: row for row in self.employees}
        if (len(parents), len(assignments), len(people)) != (
            len(self.departments),
            len(self.positions),
            len(self.employees),
        ):
            raise BusinessError("onec_duplicate", "В снимке повторяется ключ записи.")
        if any(x.int == 0 for x in [*parents, *people, *(p for p, _ in assignments)]):
            raise BusinessError("onec_guid", "Пустой GUID записи недопустим.")
        checked = set()
        for department in self.departments:
            cursor, seen = department.id, set()
            while cursor is not None and cursor not in checked:
                if cursor in seen or cursor not in parents:
                    raise BusinessError(
                        "onec_parent", "Цикл или неизвестный родитель подразделения."
                    )
                seen.add(cursor)
                cursor = parents[cursor]
            checked.update(seen)
            if department.manager_id is not None and (
                department.manager_id not in people or not people[department.manager_id].is_active
            ):
                raise BusinessError(
                    "onec_manager", "Руководитель отсутствует среди действующих сотрудников."
                )
        if any(unit not in parents for _, unit in assignments):
            raise BusinessError("onec_unit", "Для должности не найден отдел.")
        for row in self.employees:
            if (row.position_id, row.department_id) not in assignments:
                raise BusinessError(
                    "onec_position", "Должность сотрудника отсутствует в его подразделении."
                )

    def rows(self):
        """Формирует только поля, которыми владеет 1С, и стабильные внешние ключи."""
        return {
            "units": {f"onec:{r.id}": {"name": r.name, "active": True} for r in self.departments},
            "positions": {
                f"onec:{r.id}:{r.department_id}": {
                    "name": r.name,
                    "unit_key": f"onec:{r.department_id}",
                    "active": True,
                }
                for r in self.positions
            },
            "employees": {
                f"onec:{r.id}": {
                    "full_name": r.full_name,
                    "full_name_genitive": r.full_name_genitive or "",
                    "email": r.email or "",
                    "phone": r.phone or "",
                    "internal_phone": r.internal_phone or "",
                    "active": r.is_active,
                    "unit_key": f"onec:{r.department_id}",
                    "position_key": f"onec:{r.position_id}:{r.department_id}",
                }
                for r in self.employees
            },
        }


class OrganizationSync:
    """Сериализует переход на 1С, сохраняя внутренние UUID и ручные профили ATS."""

    def __init__(self, directory, integrations, http, clock):
        """Получает те же хранилища и сетевые ограничения, что остальные use cases."""
        self.directory, self.integrations, self.http, self.clock = (
            directory,
            integrations,
            http,
            clock,
        )

    def run(self, actor, *, digest="", matches=None, automatic=False):
        """Сравнивает просмотренный снимок с текущим, применяет его одной транзакцией."""
        actor.require("configure")
        actor.require("manage_directory")
        try:
            return self._read_snapshot(actor, digest, matches or {}, automatic)
        except BusinessError as error:
            with self.directory.uow.transaction():
                row = self.integrations.repository.get("onec", lock=True)
                self.integrations.repository.directory_synced(
                    {
                        **row["directory_state"],
                        "last_checked": self.clock().isoformat(),
                        "status": "failed",
                        "error": error.code,
                    }
                )
            raise

    def _read_snapshot(self, actor, digest, matches, automatic):
        """Сериализует запрос и применение актуального снимка на строке интеграции."""
        with self.directory.uow.transaction():
            row = self.integrations.repository.get("onec", lock=True)
            config, secrets = self.integrations.runtime("onec")
            url = config.get("directory_url")
            if not config.get("enabled") or not url:
                raise BusinessError(
                    "onec_endpoint", "Для получения справочников укажите URL и включите 1С."
                )
            self.integrations.network_policy.check_onec_network(url)
            auth = (
                (config["username"], secrets.get("password", ""))
                if config.get("username")
                else None
            )
            response = self.http.request(
                "GET", url, internal=True, auth=auth, timeout=config.get("timeout_seconds", 60)
            )
            snapshot = OrganizationSnapshot.parse(response.content)
            report = self.reconcile(
                actor, snapshot, row["directory_state"], digest, matches or {}, automatic, url
            )
            if not report["applied"]:
                self.integrations.repository.directory_synced(
                    {
                        **row["directory_state"],
                        "last_checked": self.clock().isoformat(),
                        "status": "preview",
                        "error": "",
                    }
                )
            return report

    def reconcile(self, actor, snapshot, state, digest, matches, automatic, url):
        """Предлагает совпадения только для явного выбора и никогда не объединяет однофамильцев автоматически."""
        repo = self.directory.repository
        rows = snapshot.rows()
        current = {kind: {r["external_key"]: r for r in repo.list(kind)} for kind in rows}
        signature = {
            "snapshot": [sorted(v.items()) for v in rows.values()],
            "links": sorted(
                (str(r.id), str(r.parent_id), str(r.manager_id)) for r in snapshot.departments
            ),
            "existing": [
                sorted(
                    (k, v["id"], v["active"], v.get("name", v.get("full_name")))
                    for k, v in group.items()
                )
                for group in current.values()
            ],
            "source": url,
        }
        token = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
        apply = bool(digest) or automatic
        if (digest and digest != token) or (
            automatic and (not state.get("last_success") or state.get("source") != url)
        ):
            raise BusinessError(
                "onec_review",
                "Снимок или источник изменился. Повторите предварительный просмотр.",
                409,
            )
        report = {
            "digest": token,
            "counts": {},
            "matches": [],
            "legacy": [],
            "missing": [],
            "applied": apply,
        }
        ids = {kind: {} for kind in rows}
        used = set()
        refs = repo.organization_references(actor)
        for kind, batch in rows.items():
            label = "full_name" if kind == "employees" else "name"
            existing = current[kind]
            legacy = [r for k, r in existing.items() if not k.startswith("onec:")]
            by_name = {}
            for item in legacy:
                by_name.setdefault(item[label].casefold(), []).append(item)
            report["counts"][kind] = len(batch)
            for r in legacy:
                report["legacy"].append(
                    {
                        "kind": kind,
                        "name": r[label],
                        "id": r["id"],
                        "links": refs.get(r["id"], []),
                        "references": len(refs.get(r["id"], [])),
                    }
                )
            for k, r in existing.items():
                if k.startswith("onec:") and r["active"] and k not in batch:
                    report["missing"].append({"kind": kind, "name": r[label]})
                    if automatic:
                        raise BusinessError(
                            "onec_review",
                            "Для исключения отсутствующих записей нужен просмотр полного снимка.",
                        )
                    if apply:
                        repo.save(kind, {"active": False}, r["id"])
            for key, incoming in batch.items():
                found = existing.get(key)
                if not found:
                    options = by_name.get(incoming[label].casefold(), [])
                    report["matches"].append(
                        {
                            "kind": kind,
                            "key": key,
                            "name": incoming[label],
                            "options": [
                                {
                                    "id": r["id"],
                                    "name": r[label],
                                    "references": len(refs.get(r["id"], [])),
                                }
                                for r in options
                            ],
                        }
                    )
                    if matches.get(key):
                        found = next(
                            (r for r in options if r["id"] == matches[key] and r["id"] not in used),
                            None,
                        )
                        if not found:
                            raise BusinessError(
                                "onec_match", "Недопустимое или повторное сопоставление."
                            )
                        used.add(found["id"])
                if not apply:
                    continue
                values = {**incoming, "external_key": key}
                for relation in ("unit", "position"):
                    if relation + "_key" in values:
                        values[relation + "_id"] = ids[
                            {"unit": "units", "position": "positions"}[relation]
                        ][values.pop(relation + "_key")]
                if not found or any(found.get(k) != v for k, v in values.items()):
                    found = repo.save(kind, values, found["id"] if found else None)
                ids[kind][key] = found["id"]
        if apply:
            for r in snapshot.departments:
                pk = ids["units"][f"onec:{r.id}"]
                values = {
                    "parent_id": ids["units"].get(f"onec:{r.parent_id}"),
                    "manager_id": ids["employees"].get(f"onec:{r.manager_id}"),
                }
                old = repo.get("units", pk)
                if any(old[k] != v for k, v in values.items()):
                    repo.save("units", values, pk)
            self.integrations.repository.directory_synced(
                {
                    "last_success": self.clock().isoformat(),
                    "last_checked": self.clock().isoformat(),
                    "status": "succeeded",
                    "error": "",
                    "counts": report["counts"],
                    "source": url,
                }
            )
            self.directory.audit.record(
                actor.id or None,
                "onec_directories",
                "organization",
                description="Применён подтверждённый полный снимок 1С.",
            )
        return report
