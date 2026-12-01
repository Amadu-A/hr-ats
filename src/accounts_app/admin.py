# src/accounts_app/admin.py
"""Штатное управление пользователями, временными паролями, группами и индивидуальными запретами."""

from __future__ import annotations

from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import UserChangeForm

from accounts_app.models import User


class ATSUserChangeForm(UserChangeForm):
    """Индивидуальные запреты выбираются из известных permission codes, не вводятся произвольным JSON."""

    denied_permissions = forms.MultipleChoiceField(
        label="Индивидуальные запреты",
        required=False,
        choices=User._meta.permissions,
        widget=forms.CheckboxSelectMultiple,
    )

    class Meta(UserChangeForm.Meta):
        """Использует кастомную учётную запись с UUID и employee relation."""

        model = User


@admin.register(User)
class ATSUserAdmin(UserAdmin):
    """Не хранит пароль открытым текстом и позволяет деактивацию с сохранением истории."""

    fieldsets = UserAdmin.fieldsets + (("HR ATS", {"fields": ("employee", "denied_permissions")}),)
    add_fieldsets = UserAdmin.add_fieldsets
    list_display = ("username", "last_name", "first_name", "employee", "is_active", "is_staff")
    list_filter = ("is_active", "is_staff", "groups")
    autocomplete_fields = ("employee",)
    form = ATSUserChangeForm

    def has_delete_permission(self, request, obj=None):
        """История сохраняет автора; вместо удаления доступна деактивация пользователя."""
        return False
