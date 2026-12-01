# src/persistence_app/migrations/0002_candidate_shift_budget.py
"""Схема первоначальных таблиц и связей ATS; применяет только миграции проекта."""

from django.db import migrations, models


class Migration(migrations.Migration):
    """Фиксирует проверяемую версию собственной схемы без загрузки рабочих данных."""

    dependencies = [
        ("persistence_app", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="candidate",
            name="shift_budget",
            field=models.JSONField(default=dict),
        ),
    ]
