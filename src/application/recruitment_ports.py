# src/application/recruitment_ports.py
"""Порты набора сотрудников и снимков вакансий без зависимости от Django ORM."""

from __future__ import annotations

from typing import Protocol

from domain.common import Actor


class RecruitmentRepository(Protocol):
    """Доступ к вакансиям и кандидатам с предметной областью видимости."""

    def pending_approvals(self, vacancy_id: str) -> bool:
        """Проверяет активные согласования вакансии."""
        ...

    def vacancies(self, actor: Actor, filters: dict) -> list[dict]:
        """Возвращает только доступные вакансии."""
        ...

    def vacancy(self, actor: Actor, pk: str, lock: bool = False) -> dict:
        """Проверяет область видимости и при необходимости блокирует строку."""
        ...

    def save_vacancy(self, values: dict, pk: str | None = None) -> dict:
        """Сохраняет проверенные application поля."""
        ...

    def candidate(self, actor: Actor, pk: str, lock: bool = False) -> dict:
        """Проверяет доступ к кандидату и его вакансии."""
        ...

    def candidates(self, actor: Actor, vacancy_id: str) -> list[dict]:
        """Выдаёт ограниченный список кандидатов вакансии."""
        ...

    def save_candidate(self, values: dict, pk: str | None = None) -> dict:
        """Сохраняет анкету без раскрытия ORM наружу."""
        ...

    def related(self, kind: str, candidate_id: str) -> list[dict]:
        """Читает интервью, мнения и документы уже авторизованной карточки."""
        ...

    def save_related(self, kind: str, values: dict, pk: str | None = None) -> dict:
        """Создаёт проверенный предметный объект."""
        ...

    def questions(self, vacancy_id: str) -> list[dict]:
        """Возвращает вопросы с выключенными и неподтверждёнными предложениями."""
        ...

    def history(self, vacancy_id: str, actor: Actor) -> list[dict]:
        """Возвращает неизменяемую историю вакансии."""
        ...


class DirectoryRepository(Protocol):
    """Справочники, ссылки на сотрудников и валидация назначенных исполнителей."""

    def list(self, kind: str) -> list[dict]:
        """Возвращает элементы одного разрешённого справочника."""
        ...

    def get(self, kind: str, pk: str) -> dict:
        """Возвращает элемент или предметную 404."""
        ...

    def users(self) -> list[dict]:
        """Выдаёт активных пользователей без секретов и hash паролей."""
        ...

    def save(self, kind: str, values: dict, pk: str | None = None) -> dict:
        """Сохраняет справочник после предметной валидации."""
        ...
