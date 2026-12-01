# src/accounts_app/migrations/0001_initial.py
"""Схема первоначальных таблиц и связей ATS; применяет только миграции проекта."""

import uuid

import django.contrib.auth.models
import django.contrib.auth.validators
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    """Фиксирует проверяемую версию собственной схемы без загрузки рабочих данных."""

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="User",
            fields=[
                ("password", models.CharField(max_length=128, verbose_name="password")),
                (
                    "last_login",
                    models.DateTimeField(blank=True, null=True, verbose_name="last login"),
                ),
                (
                    "is_superuser",
                    models.BooleanField(
                        default=False,
                        help_text="Designates that this user has all permissions without explicitly assigning them.",
                        verbose_name="superuser status",
                    ),
                ),
                (
                    "username",
                    models.CharField(
                        error_messages={"unique": "A user with that username already exists."},
                        help_text="Required. 150 characters or fewer. Letters, digits and @/./+/-/_ only.",
                        max_length=150,
                        unique=True,
                        validators=[django.contrib.auth.validators.UnicodeUsernameValidator()],
                        verbose_name="username",
                    ),
                ),
                (
                    "first_name",
                    models.CharField(blank=True, max_length=150, verbose_name="first name"),
                ),
                (
                    "last_name",
                    models.CharField(blank=True, max_length=150, verbose_name="last name"),
                ),
                (
                    "email",
                    models.EmailField(blank=True, max_length=254, verbose_name="email address"),
                ),
                (
                    "is_staff",
                    models.BooleanField(
                        default=False,
                        help_text="Designates whether the user can log into this admin site.",
                        verbose_name="staff status",
                    ),
                ),
                (
                    "is_active",
                    models.BooleanField(
                        default=True,
                        help_text="Designates whether this user should be treated as active. Unselect this instead of deleting accounts.",
                        verbose_name="active",
                    ),
                ),
                (
                    "date_joined",
                    models.DateTimeField(
                        default=django.utils.timezone.now, verbose_name="date joined"
                    ),
                ),
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("denied_permissions", models.JSONField(blank=True, default=list)),
            ],
            options={
                "permissions": [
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
                ],
            },
            managers=[
                ("objects", django.contrib.auth.models.UserManager()),
            ],
        ),
    ]
