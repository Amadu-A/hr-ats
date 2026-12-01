# tests/functional/test_concurrency.py
"""Реальные конкурентные транзакции PostgreSQL; SQLite не выдаётся за проверку row locks."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import close_old_connections, connection, connections

from core import container
from domain.common import BusinessError
from persistence_app.models import ApprovalStep

pytestmark = [pytest.mark.postgresql, pytest.mark.django_db(transaction=True)]


def test_concurrent_decisions_have_one_winner(team, candidate):
    """Два одновременных голоса за один шаг дают один успех и один конфликт."""
    if connection.vendor != "postgresql":
        pytest.skip("Требуется реальный PostgreSQL")
    approval = container.workflow_service().submit(team.hr.actor, candidate["id"], "candidate", {})
    step_id = approval["steps"][0]["id"]
    barrier = Barrier(2)

    def decide():
        """Открывает отдельное DB-соединение в потоке и выполняет ту же application-операцию."""
        close_old_connections()
        barrier.wait(timeout=10)
        try:
            container.workflow_service().decide(
                team.manager.actor, approval["id"], step_id, "approved", "Параллельная проверка"
            )
            return "approved"
        except BusinessError as error:
            return error.code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: decide(), range(2)))
    assert sorted(results) == ["approved", "decision_state"]
    assert ApprovalStep.objects.get(pk=step_id).status == "approved"


def test_revoke_and_next_start_are_serialized(team, candidate):
    """Отзыв и начало следующего этапа не оставляют две одновременно готовые задачи."""
    if connection.vendor != "postgresql":
        pytest.skip("Требуется реальный PostgreSQL")
    workflow = container.workflow_service()
    approval = workflow.submit(team.hr.actor, candidate["id"], "candidate", {})
    first, second = approval["steps"]
    workflow.decide(team.manager.actor, approval["id"], first["id"], "approved", "Проверено")
    barrier = Barrier(2)

    def operation(action):
        """Использует отдельное соединение и синхронизирует начало конкурирующих запросов."""
        close_old_connections()
        barrier.wait(timeout=10)
        try:
            if action == "revoke":
                container.workflow_service().revoke(
                    team.manager.actor, approval["id"], first["id"], "Нужна правка"
                )
            else:
                container.workflow_service().start_step(
                    team.director.actor, approval["id"], second["id"]
                )
            return action
        except BusinessError as error:
            return error.code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(operation, ["revoke", "start"]))
    states = list(ApprovalStep.objects.filter(approval_id=approval["id"]).order_by("order"))
    assert (states[0].status, states[1].status) in (("ready", "waiting"), ("approved", "ready")), (
        outcomes
    )
    assert not (states[0].status == "ready" and states[1].started_at)
