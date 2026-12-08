# src/interface/forms.py
"""Обычные Django Forms без ORM: русские поля и преобразование HTTP-значений в команды."""

from __future__ import annotations

from django import forms

from domain.vacancy import SOURCES

QUESTIONNAIRE_LABELS = {
    "full_name": "ФИО",
    "phone": "Телефон",
    "email": "Email",
    "current_position": "Текущая должность",
    "employer": "Текущее место работы",
    "education": "Образование",
    "desired_income": "Желаемый доход",
    "work_mode": "Желаемый режим работы",
    "notice_period": "Срок выхода",
    "internship": "Отношение к двухнедельной стажировке",
    "travel": "Отношение к командировкам",
    "tickets": "Нужны ли билеты",
    "housing": "Нужно ли жильё",
    "hobbies": "Хобби",
    "achievements": "Достижения",
    "leaving_reason": "Причина ухода",
    "relatives": "Родственники в компании",
    "entrepreneurship": "ИП / самозанятость",
}


class StyledForm(forms.Form):
    """Применяет единый доступный стиль и сохраняет серверную проверку каждого поля."""

    def __init__(self, *args, **kwargs):
        """Добавляет CSS-класс без inline оформления."""
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "form__input"


class VacancyForm(StyledForm):
    """Каскадная заявка с возможностью ручной новой должности."""

    unit_id = forms.ChoiceField(label="Подразделение")
    position_id = forms.ChoiceField(label="Должность из справочника", required=False)
    title = forms.CharField(
        label="Новая должность (если её нет в справочнике)", required=False, max_length=250
    )
    customer_employee_id = forms.ChoiceField(label="Заказчик", required=False)
    headcount = forms.IntegerField(
        label="Количество сотрудников", min_value=1, max_value=1000, initial=1
    )
    employment_type = forms.ChoiceField(
        label="Формат занятости",
        choices=[("office", "Офис"), ("remote", "Удалённо"), ("shift", "Вахта")],
    )
    comment = forms.CharField(label="Комментарий", widget=forms.Textarea, required=False)

    def __init__(self, *args, choices=None, **kwargs):
        """Принимает уже авторизованные DTO справочников без ModelChoiceField."""
        super().__init__(*args, **kwargs)
        choices = choices or {}
        self.fields["unit_id"].choices = [
            (row["id"], row.get("path", row["name"])) for row in choices.get("units", [])
        ]
        self.fields["position_id"].choices = [("", "Указать новую должность")] + [
            (row["id"], row["name"]) for row in choices.get("positions", [])
        ]
        self.fields["customer_employee_id"].choices = [("", "Текущий пользователь")] + [
            (row["id"], row["full_name"]) for row in choices.get("employees", [])
        ]


class CandidateForm(StyledForm):
    """Первоначальные контакты кандидата; остальные поля доступны в анкете."""

    full_name = forms.CharField(label="ФИО", max_length=250)
    email = forms.EmailField(label="Email", required=False)
    phone = forms.CharField(label="Телефон", max_length=80, required=False)

    source = forms.ChoiceField(
        label="Источник",
        required=False,
        choices=[("", "Выберите источник")] + [(s, s) for s in SOURCES],
    )

    def __init__(self, *args, salary_allowed=False, **kwargs):
        """Добавляет денежное поле только допущенным пользователям."""
        super().__init__(*args, **kwargs)
        if salary_allowed:
            self.fields["desired_income"] = forms.DecimalField(
                label="Ожидания по доходу, ₽",
                required=False,
                min_value=0,
                max_digits=12,
                decimal_places=2,
                widget=forms.NumberInput(attrs={"class": "form__input"}),
            )


class QuestionnaireForm(StyledForm):
    """Восемнадцать полей заполненности; отсутствие ответа отличается от «нет»."""

    def __init__(self, *args, salary_allowed=False, **kwargs):
        """Скрывает желаемый доход по серверному разрешению."""
        super().__init__(*args, **kwargs)
        for key, label in QUESTIONNAIRE_LABELS.items():
            if key == "desired_income" and not salary_allowed:
                continue
            field_type = forms.EmailField if key == "email" else forms.CharField
            self.fields[key] = field_type(
                label=label,
                required=key == "full_name",
                max_length=2000,
                widget=forms.Textarea(attrs={"rows": 2, "class": "form__input"})
                if key in ("achievements", "education", "leaving_reason")
                else forms.TextInput(attrs={"class": "form__input"}),
            )


class ProfileForm(StyledForm):
    """Редактор профиля и матрицы категорий; зарплата доступна отдельным разрешением."""

    duties = forms.CharField(label="Обязанности", widget=forms.Textarea, required=False)
    requirements = forms.CharField(label="Требования", widget=forms.Textarea, required=False)
    welcome = forms.CharField(label="Приветствуется", widget=forms.Textarea, required=False)
    terms = forms.CharField(label="Условия", widget=forms.Textarea, required=False)
    soft_skills = forms.CharField(
        label="Личные качества (по одному в строке)", widget=forms.Textarea, required=False
    )
    skills = forms.CharField(
        label="ЗУН (по одному в строке)", widget=forms.Textarea, required=False
    )
    work_mode = forms.CharField(label="Формат работы", required=False)
    schedule = forms.CharField(label="График", required=False)
    location = forms.CharField(label="Место работы", required=False)

    def __init__(self, *args, profile=None, salary_allowed=False, **kwargs):
        """Разворачивает снимок в обычные поля формы."""
        profile = profile or {}
        kwargs.setdefault(
            "initial",
            {
                key: "\n".join(value)
                if isinstance(value, list) and key in ("soft_skills", "skills")
                else value
                for key, value in profile.items()
            },
        )
        super().__init__(*args, **kwargs)
        if salary_allowed:
            self.fields["ktu"] = forms.CharField(
                label="КТУ", required=False, widget=forms.TextInput(attrs={"class": "form__input"})
            )
            self.fields["overtime"] = forms.CharField(
                label="Переработки",
                required=False,
                widget=forms.TextInput(attrs={"class": "form__input"}),
            )
            for category in range(1, 5):
                row = next(
                    (
                        item
                        for item in profile.get("salary_matrix", [])
                        if str(item.get("category")) == str(category)
                    ),
                    {},
                )
                for key, label in (
                    ("onsite_probation", "Офис: испытательный срок"),
                    ("onsite_after", "Офис: после испытательного срока"),
                    ("remote_probation", "Удалённо: испытательный срок"),
                    ("remote_after", "Удалённо: после испытательного срока"),
                ):
                    self.fields[f"salary_{category}_{key}"] = forms.DecimalField(
                        label=f"Категория {category} · {label}",
                        min_value=0,
                        max_digits=12,
                        decimal_places=2,
                        required=False,
                        initial=row.get(key),
                        widget=forms.NumberInput(attrs={"class": "form__input", "step": "0.01"}),
                    )

    def text_fields(self):
        """Возвращает отдельные поля профиля вне табличной матрицы."""
        return [self[name] for name in self.fields if not name.startswith("salary_")]

    def salary_rows(self):
        """Возвращает четыре категории с доступными подписанными полями сумм."""
        if "salary_1_onsite_probation" not in self.fields:
            return []
        return [
            [
                self[f"salary_{n}_{k}"]
                for k in ("onsite_probation", "onsite_after", "remote_probation", "remote_after")
            ]
            for n in range(1, 5)
        ]

    def command(self) -> dict:
        """Собирает профиль из проверенных полей, сохраняя денежные суммы строками Decimal."""
        result = {
            key: value for key, value in self.cleaned_data.items() if not key.startswith("salary_")
        }
        for key in ("soft_skills", "skills"):
            result[key] = [
                line.strip() for line in result.get(key, "").splitlines() if line.strip()
            ]
        matrix = []
        for category in range(1, 5):
            row = {
                key: str(self.cleaned_data[f"salary_{category}_{key}"])
                for key in ("onsite_probation", "onsite_after", "remote_probation", "remote_after")
                if self.cleaned_data.get(f"salary_{category}_{key}") is not None
            }
            if row:
                matrix.append({"category": category, **row})
        if "salary_1_onsite_probation" in self.fields:
            result["salary_matrix"] = matrix
        return result


class InterviewForm(StyledForm):
    """Назначение одной встречи с явно указанным интервьюером."""

    interviewer_id = forms.ChoiceField(label="Интервьюер")
    kind = forms.ChoiceField(
        label="Вид собеседования",
        choices=[
            ("hr", "HR-собеседование"),
            ("technical", "Профессиональное"),
            ("director", "У генерального директора"),
        ],
    )
    starts_at = forms.DateTimeField(
        label="Начало", widget=forms.DateTimeInput(attrs={"type": "datetime-local"})
    )
    ends_at = forms.DateTimeField(
        label="Окончание", widget=forms.DateTimeInput(attrs={"type": "datetime-local"})
    )

    def __init__(self, *args, users=None, **kwargs):
        """Выбирает только активных пользователей из application DTO."""
        super().__init__(*args, **kwargs)
        self.fields["interviewer_id"].choices = [
            (user["id"], user["name"])
            for user in users or []
            if user["admin"] or "interview" in user["permissions"]
        ]


class OfferForm(StyledForm):
    """Конструктор условий оффера со сводкой, подтверждаемой HR."""

    manager = forms.CharField(label="Руководитель", max_length=250)
    manager_genitive = forms.CharField(
        label="ФИО руководителя в родительном падеже", max_length=250
    )
    manager_phone = forms.CharField(label="Телефон руководителя", required=False)
    office = forms.CharField(label="Офис / место работы")
    schedule = forms.CharField(label="График")
    start_date = forms.DateField(
        label="Дата выхода", widget=forms.DateInput(attrs={"type": "date"})
    )
    category = forms.ChoiceField(
        label="Категория", choices=[(str(value), str(value)) for value in range(1, 5)]
    )
    work_mode = forms.ChoiceField(
        label="Формат работы", choices=[("onsite", "Офис"), ("remote", "Удалённо")]
    )
    salary_probation = forms.DecimalField(
        label="Оклад на испытательном сроке", min_value=0, decimal_places=2, max_digits=12
    )
    salary_after = forms.DecimalField(
        label="Оклад после испытательного срока", min_value=0, decimal_places=2, max_digits=12
    )
    summary = forms.CharField(label="Фактическая сводка анкеты и оценок", widget=forms.Textarea)
    summary_confirmed = forms.BooleanField(label="Проверена фактическая точность сводки")
    template_id = forms.ChoiceField(label="Шаблон предложения", required=False)

    def __init__(self, *args, templates=None, **kwargs):
        """Предлагает только активные редактируемые шаблоны."""
        super().__init__(*args, **kwargs)
        self.fields["template_id"].choices = [("", "Стандартный шаблон по макету")] + [
            (row["id"], row["name"]) for row in templates or [] if row.get("active", True)
        ]


class QuestionForm(StyledForm):
    """Вопрос, группа, порядок и ручное подтверждение предложения AI."""

    text = forms.CharField(label="Вопрос", widget=forms.Textarea)
    expected_answer = forms.CharField(
        label="Эталонный ответ", widget=forms.Textarea, required=False
    )
    group = forms.ChoiceField(
        label="Группа",
        choices=[
            ("hard_general", "Hard skills: общие"),
            ("hard_position", "Hard skills: по должности"),
            ("values", "Ценности"),
        ],
    )
    order = forms.IntegerField(label="Порядок", min_value=0, initial=0)
    active = forms.BooleanField(label="Предлагать в новых интервью", required=False, initial=True)
    confirmed = forms.BooleanField(
        label="Проверено и подтверждено HR", required=False, initial=True
    )
