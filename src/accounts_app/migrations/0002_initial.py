# src/accounts_app/migrations/0002_initial.py
"""Схема первоначальных таблиц и связей ATS; применяет только миграции проекта."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """Фиксирует проверяемую версию собственной схемы без загрузки рабочих данных."""

    initial = True

    dependencies = [
        ("accounts_app", "0001_initial"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("persistence_app", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="employee",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                to="persistence_app.employee",
            ),
        ),
        migrations.AddField(
            model_name="user",
            name="groups",
            field=models.ManyToManyField(
                blank=True,
                help_text="The groups this user belongs to. A user will get all permissions granted to each of their groups.",
                related_name="user_set",
                related_query_name="user",
                to="auth.group",
                verbose_name="groups",
            ),
        ),
        migrations.AddField(
            model_name="user",
            name="user_permissions",
            field=models.ManyToManyField(
                blank=True,
                help_text="Specific permissions for this user.",
                related_name="user_set",
                related_query_name="user",
                to="auth.permission",
                verbose_name="user permissions",
            ),
        ),
    ]
