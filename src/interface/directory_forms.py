# src/interface/directory_forms.py
"""Компактные формы справочников с предметными полями вместо редактирования произвольного JSON."""

from __future__ import annotations

import hashlib

from django import forms

from domain.directory import DIRECTORY_LABELS
from interface.forms import StyledForm

KINDS = DIRECTORY_LABELS
EXTRA_FIELDS = {
    "reasons": [("description", "Пояснение")],
    "offices": [("address", "Адрес"), ("schedule", "График")],
    "soft_skills": [
        ("description", "Описание"),
        ("questions", "Эталонные вопросы, по одному в строке"),
    ],
    "skills": [("description", "Знания, умения, навыки")],
    "questions": [
        ("text", "Формулировка"),
        ("expected_answer", "Эталонный ответ"),
        ("group", "Группа: hard_general / hard_position / values"),
    ],
    "salary": [
        ("category", "Категория 1–4"),
        ("onsite_probation", "Офис: испытательный срок"),
        ("onsite_after", "Офис: после испытательного срока"),
        ("remote_probation", "Удалённо: испытательный срок"),
        ("remote_after", "Удалённо: после испытательного срока"),
    ],
    "shift_rates": [("grade", "Разряд"), ("rate", "Часовая ставка")],
    "stop_factors": [("description", "Описание: требует проверки и пояснения человека")],
    "it_templates": [
        ("software", "Программное обеспечение"),
        ("hardware", "Оборудование"),
        ("access", "Доступы"),
        ("network", "Сетевые ресурсы"),
        ("email", "Корпоративная почта"),
        ("domain", "Доменная учётная запись"),
        ("sim", "SIM"),
    ],
    "offer_templates": [
        ("body", "Текст предложения с полями {{full_name}}, {{title}}, {{unit}}, {{start_date}}")
    ],
    "email_templates": [("subject", "Тема"), ("body", "Текст письма")],
    "checklists": [
        ("items", "Пункты чек-листа, по одному в строке"),
        ("phase", "Этап: before / day / after"),
        ("offset", "Дней относительно даты выхода"),
    ],
}


class DirectoryForm(StyledForm):
    """Создание и редактирование одного разрешённого вида справочника."""

    def __init__(self, *args, kind="units", choices=None, entry=None, **kwargs):
        """Получает готовые DTO; внешние ключи выбираются из авторизованных списков."""
        self.kind, self.entry = kind, entry or {}
        initial = {**self.entry, **self.entry.get("data", {})}
        if kind == "checklists":
            initial["items"] = "\n".join(item["title"] for item in initial.get("items", []))
        for key, value in initial.copy().items():
            if isinstance(value, list) and all(isinstance(item, str) for item in value):
                initial[key] = "\n".join(value)
        kwargs.setdefault("initial", initial)
        super().__init__(*args, **kwargs)
        choices = choices or {}
        name = "full_name" if kind == "employees" else "name"
        self.fields[name] = forms.CharField(
            label="ФИО" if kind == "employees" else "Название", max_length=250
        )
        if kind in ("units", "positions", "employees"):
            key = "parent_id" if kind == "units" else "unit_id"
            self.fields[key] = forms.ChoiceField(
                label="Родительское подразделение" if kind == "units" else "Подразделение",
                required=kind != "units",
                choices=[("", "—")]
                + [(row["id"], row["name"]) for row in choices.get("units", [])],
            )
        if kind == "employees":
            self.fields["position_id"] = forms.ChoiceField(
                label="Должность",
                required=False,
                choices=[("", "Не указана")]
                + [(row["id"], row["name"]) for row in choices.get("positions", [])],
            )
            self.fields["email"] = forms.EmailField(label="Email", required=False)
            self.fields["phone"] = forms.CharField(label="Телефон", required=False)
        if kind == "units":
            self.fields["manager_id"] = forms.ChoiceField(
                label="Руководитель",
                required=False,
                choices=[("", "Не указан")]
                + [(row["id"], row["full_name"]) for row in choices.get("employees", [])],
            )
        if kind == "positions":
            self.fields["employment_type"] = forms.ChoiceField(
                label="Тип должности",
                choices=[("office", "Офис"), ("engineering", "ИТР"), ("worker", "Рабочий")],
            )
        for key, label in EXTRA_FIELDS.get(kind, []):
            if key in (
                "rate",
                "onsite_probation",
                "onsite_after",
                "remote_probation",
                "remote_after",
            ):
                self.fields[key] = forms.DecimalField(
                    label=label, required=False, min_value=0, decimal_places=2, max_digits=12
                )
            else:
                self.fields[key] = forms.CharField(
                    label=label, required=False, widget=forms.Textarea(attrs={"rows": 3})
                )
        if kind not in ("units", "positions", "employees"):
            self.fields["active"] = forms.BooleanField(
                label="Активен", required=False, initial=True
            )
        for field in self.fields.values():
            field.widget.attrs["class"] = "form__input"

    def command(self) -> dict:
        """Собирает типизированные предметные значения из проверенной формы."""
        if self.kind in ("units", "positions", "employees"):
            return {
                key: value or None if key.endswith("_id") else value
                for key, value in self.cleaned_data.items()
            }
        data = {
            key: str(value)
            for key, value in self.cleaned_data.items()
            if key not in ("name", "active")
        }
        if self.kind in ("it_templates", "soft_skills"):
            for key in (
                "software",
                "hardware",
                "access",
                "network",
                "email",
                "domain",
                "sim",
                "questions",
            ):
                if key in data:
                    data[key] = [line.strip() for line in data[key].splitlines() if line.strip()]
        if self.kind == "checklists":
            offset = int(data.get("offset") or -1)
            data["items"] = [
                {
                    "key": hashlib.sha256(title.encode()).hexdigest()[:16],
                    "title": title,
                    "phase": data.get("phase") or "before",
                    "offset": offset,
                }
                for title in data.get("items", "").splitlines()
                if title.strip()
            ]
        return {
            "name": self.cleaned_data["name"],
            "data": data,
            "active": self.cleaned_data.get("active", True),
        }
