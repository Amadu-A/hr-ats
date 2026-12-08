# src/persistence_app/admin.py
"""Просмотр служебных таблиц; изменение процессов и ciphertext через Django Admin запрещено."""

from __future__ import annotations

from django.contrib import admin

from persistence_app import models


class ReadOnlyAdmin(admin.ModelAdmin):
    """Административный просмотр не является обходным путём application-инвариантов."""

    def has_add_permission(self, request):
        """Запрещает создание workflow-записей в обход use cases."""
        return False

    def has_change_permission(self, request, obj=None):
        """Предоставляет только просмотр штатным администраторам."""
        return False

    def has_delete_permission(self, request, obj=None):
        """Запрещает удаление истории и активных процессов."""
        return False


@admin.register(models.Employee)
class EmployeeAdmin(ReadOnlyAdmin):
    """Позволяет искать сотрудника при привязке учётной записи."""

    search_fields = ("full_name",)
    list_display = ("full_name", "unit", "position")


@admin.register(models.AuditEvent)
class AuditAdmin(ReadOnlyAdmin):
    """Показывает полный журнал только штатному администратору, права ролей применяет UI вакансии."""

    def has_view_permission(self, request, obj=None):
        """Сырой журнал включает изменения условий оплаты и ограничен суперпользователем."""
        return request.user.is_superuser


for model in (
    models.Unit,
    models.Position,
    models.DirectoryEntry,
    models.Vacancy,
    models.Candidate,
    models.Approval,
    models.Offer,
    models.NewHire,
    models.Job,
    models.PersonnelEvent,
):
    admin.site.register(model, ReadOnlyAdmin)

admin.site.site_header = "Нео-Терм · HR ATS"
admin.site.site_title = "Администрирование HR ATS"
admin.site.index_title = (
    "Пользователи и служебные данные · справочники и интеграции доступны в основном интерфейсе"
)
