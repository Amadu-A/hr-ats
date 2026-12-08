# src/repositories/directory.py
"""Persistence справочников и первоначальных групп Django; ORM остаётся внутри repositories."""

from __future__ import annotations

from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db.models import Count

from accounts_app.models import User
from domain.common import BusinessError
from domain.directory import DIRECTORY_LABELS
from persistence_app import models as m
from repositories.common import dto, get_record, vacancy_scope

DIRECTORY_KINDS = {
    key: value
    for key, value in DIRECTORY_LABELS.items()
    if key not in ("units", "positions", "employees")
}
MODEL_FIELDS = {
    "units": (m.Unit, "id name parent_id external_key manager_id active import_hash"),
    "positions": (
        m.Position,
        "id name unit_id external_key profile route route_version employment_type active import_hash",
    ),
    "employees": (
        m.Employee,
        "id full_name unit_id position_id external_key email phone internal_phone full_name_genitive active import_hash",
    ),
}
ROLE_PERMISSIONS = {
    "HR": "view_all recruit edit_profile interview view_salary view_screening request_vacancy manage_directory",
    "Бизнес-аналитик": "view_all edit_profile request_vacancy manage_directory",
    "Заказчик вакансии": "view_assigned request_vacancy interview decide onboard view_salary",
    "Руководитель группы": "view_assigned interview decide onboard",
    "Руководитель отдела": "view_assigned interview decide onboard",
    "Генеральный директор": "view_all decide director view_salary view_screening",
    "Исполнительный директор": "view_assigned decide executive view_salary",
    "Экономист": "view_assigned decide economist view_salary",
    "IT-специалист": "view_assigned it_execute",
    "Менеджер по кадровому делу": "view_all onboard",
    "HR + кадровое дело": "view_all recruit edit_profile interview view_salary view_screening request_vacancy manage_directory onboard",
    "Администратор": "view_all recruit edit_profile interview view_salary view_screening request_vacancy manage_directory onboard configure erase_candidate decide director executive economist it_execute",
}


def bootstrap_roles() -> None:
    """Создаёт отсутствующие группы; настроенные владельцем права повторно не перезаписывает."""
    for name, codes in ROLE_PERMISSIONS.items():
        group, created = Group.objects.get_or_create(name=name)
        if created:
            group.permissions.set(
                Permission.objects.filter(
                    content_type__app_label="accounts_app", codename__in=codes.split()
                )
            )


class DjangoDirectoryRepository:
    """Редактирование справочников без изменения уже созданных снимков вакансий."""

    def list(self, kind: str) -> list[dict]:
        """Выдаёт разрешённый тип справочника с устойчивой сортировкой."""
        if kind in MODEL_FIELDS:
            model, fields = MODEL_FIELDS[kind]
            return [dto(row, fields) for row in model.objects.order_by("created_at")]
        if kind not in DIRECTORY_KINDS:
            raise BusinessError("directory_kind", "Неизвестный справочник.", 404)
        return [
            dto(row, "id kind name data version active external_key")
            for row in m.DirectoryEntry.objects.filter(kind=kind).order_by("name")[:5000]
        ]

    def get(self, kind: str, pk: str, lock: bool = False) -> dict:
        """Возвращает запись строго запрошенного типа."""
        if kind in MODEL_FIELDS:
            model, fields = MODEL_FIELDS[kind]
            return dto(get_record(model, pk, lock=lock), fields)
        record = get_record(m.DirectoryEntry, pk, lock=lock)
        if record.kind != kind:
            raise BusinessError("not_found", "Элемент справочника не найден.", 404)
        return dto(record, "id kind name data version active external_key")

    def organization_references(self, actor) -> dict:
        """Перечисляет видимые действующие вакансии и связи пользователей перед переходом на 1С."""
        links = {}
        fields = ("unit_id", "position_id", "customer_employee_id")
        for pk, title, *keys in (
            vacancy_scope(actor).exclude(status="closed").values_list("pk", "title", *fields)
        ):
            for key in filter(None, keys):
                links.setdefault(str(key), []).append({"label": title, "vacancy_id": str(pk)})
        for pk, employee_id in User.objects.exclude(employee_id=None).values_list(
            "pk", "employee_id"
        ):
            links.setdefault(str(employee_id), []).append(
                {"label": "Учётная запись", "user_id": str(pk) if actor.admin else ""}
            )
        return links

    def user_for_employee(self, employee_id):
        """Возвращает только действующую учётную запись явно выбранного сотрудника."""
        return (
            User.objects.filter(employee_id=employee_id, employee__active=True, is_active=True)
            .values_list("id", flat=True)
            .first()
        )

    def employee_for_user(self, user_id):
        """Возвращает активного сотрудника, явно связанного с учётной записью."""
        return (
            User.objects.filter(pk=user_id, employee__active=True)
            .values_list("employee_id", flat=True)
            .first()
        )

    def users(self) -> list[dict]:
        """Формирует список ответственных и их предметных полномочий."""
        return [
            {
                "id": str(user.id),
                "name": user.get_full_name() or user.username,
                "email": user.email,
                "employee_id": str(user.employee_id) if user.employee_id else None,
                "permissions": sorted(
                    {permission.split(".")[-1] for permission in user.get_all_permissions()}
                    - set(user.denied_permissions)
                ),
                "admin": user.is_superuser,
            }
            for user in User.objects.filter(is_active=True).prefetch_related(
                "groups__permissions", "user_permissions"
            )
        ]

    def save(self, kind: str, values: dict, pk: str | None = None) -> dict:
        """Применяет проверенные значения и увеличивает версию шаблона."""
        if kind in MODEL_FIELDS:
            model, _ = MODEL_FIELDS[kind]
            row = get_record(model, pk) if pk else model()
        else:
            row = get_record(m.DirectoryEntry, pk) if pk else m.DirectoryEntry(kind=kind)
            row.version += int(bool(pk))
        for key, value in values.items():
            setattr(row, key, value)
        try:
            row.full_clean()
        except ValidationError:
            raise BusinessError(
                "directory_validation",
                "Проверьте обязательные поля, ссылки, уникальность и формат значений справочника.",
            ) from None
        row.save()
        return self.get(kind, str(row.id))

    def imported(self, kind: str, external_key: str) -> dict | None:
        """Ищет по стабильному ключу источника, не объединяя людей по фамилии."""
        model, fields = MODEL_FIELDS[kind]
        row = model.objects.filter(external_key=external_key).first()
        return dto(row, fields) if row else None

    def counts(self) -> dict:
        """Возвращает реальные SQL-счётчики и проверку внешних ключей/дубликатов."""
        return {
            "units": m.Unit.objects.count(),
            "positions": m.Position.objects.count(),
            "employees": m.Employee.objects.count(),
            "duplicate_external_keys": sum(
                model.objects.values("external_key")
                .annotate(count=Count("id"))
                .filter(count__gt=1)
                .count()
                for model, _ in MODEL_FIELDS.values()
            ),
            "levels": self._levels(),
            "managers": m.Unit.objects.filter(manager__isnull=False).count(),
            "employees_without_unit": m.Employee.objects.filter(unit__isnull=True).count(),
        }

    def _levels(self) -> dict:
        """Подсчитывает глубину иерархии с обнаружением циклов."""
        parents = {
            str(row.id): str(row.parent_id) if row.parent_id else None
            for row in m.Unit.objects.all()
        }
        result = {}
        for pk in parents:
            level, current, seen = 0, pk, set()
            while current:
                if current in seen:
                    raise BusinessError("unit_cycle", "Цикл в иерархии подразделений.")
                seen.add(current)
                current = parents.get(current)
                level += 1
            result[str(level)] = result.get(str(level), 0) + 1
        return result
