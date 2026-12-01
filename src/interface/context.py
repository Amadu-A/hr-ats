# src/interface/context.py
"""Преобразование Django session identity в независимый предметный Actor."""

from __future__ import annotations

from domain.common import Actor


def actor_context(request) -> Actor:
    """Назначения групп и индивидуальные права дополняются явными запретами пользователя."""
    permissions = frozenset(
        permission.split(".")[-1]
        for permission in request.user.get_all_permissions()
        if permission.startswith("accounts_app.")
    ) - frozenset(request.user.denied_permissions)
    return Actor(str(request.user.id), permissions, request.user.is_superuser)


def capabilities(actor: Actor) -> dict:
    """Готовит только признаки для видимости контролов; защита остаётся в application."""
    return {
        name: actor.allows(name)
        for name in (
            "recruit",
            "request_vacancy",
            "edit_profile",
            "interview",
            "decide",
            "view_salary",
            "view_screening",
            "onboard",
            "it_execute",
            "configure",
            "manage_directory",
            "erase_candidate",
        )
    }
