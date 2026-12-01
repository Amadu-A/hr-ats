# src/accounts_app/models.py
"""Учётные записи отдельно от справочника сотрудников; права назначаются группами Django."""

from __future__ import annotations

import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Пользователь с UUID и необязательной привязкой к сотруднику справочника."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.OneToOneField(
        "persistence_app.Employee", null=True, blank=True, on_delete=models.SET_NULL
    )
    denied_permissions = models.JSONField(default=list, blank=True)

    class Meta:
        """Предметные разрешения дополняют штатные model permissions Django."""

        permissions = [
            ("view_all", "Просмотр всех вакансий"),
            ("view_assigned", "Просмотр назначенных вакансий"),
            ("recruit", "Подбор кандидатов"),
            ("request_vacancy", "Создание заявки"),
            ("edit_profile", "Редактирование профиля вакансии"),
            ("interview", "Проведение интервью"),
            ("decide", "Решения согласований"),
            ("director", "Утверждение генеральным директором"),
            ("economist", "Согласование бюджета"),
            ("view_salary", "Просмотр оплаты труда"),
            ("executive", "Утверждение исполнительным директором"),
            ("view_screening", "Просмотр отчётов СБ"),
            ("onboard", "Кадровые чек-листы"),
            ("it_execute", "Исполнение IT-заявок"),
            ("configure", "Настройки интеграций"),
            ("manage_directory", "Редактирование справочников"),
            ("erase_candidate", "Удаление персональных данных"),
        ]
