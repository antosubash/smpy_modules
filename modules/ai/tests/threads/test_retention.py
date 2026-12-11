"""Tests for expired idle thread retention cleanup."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic_ai.messages import ModelRequest, UserPromptPart
from sm_ai.core.tenancy import tenant_scope
from sm_ai.models.thread import AiThread
from sm_ai.threads.protocol import PendingApproval, PendingToolCall
from sm_ai.threads.retention import purge_expired_threads, purge_expired_threads_all_tenants
from sm_ai.threads.store import SqlModelThreadStore
from sqlalchemy import update
from sqlmodel import col


async def _backdate(session, thread_id: str, when: datetime) -> None:
    await session.execute(
        update(AiThread).where(col(AiThread.id) == thread_id).values(updated_at=when)
    )
    await session.flush()


@pytest.mark.asyncio
async def test_purge_expired_threads_respects_status_cutoff_and_zero_disable(thread_db):
    store = SqlModelThreadStore()
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    old = now - timedelta(days=100)
    recent = now - timedelta(days=10)

    with tenant_scope("tenant-a"):
        async with thread_db() as session:
            t_old_idle = await store.create_thread(session, user_id="u1", agent_id="a1")
            await store.append_messages(
                session,
                t_old_idle.id,
                run_id="r1",
                messages=[ModelRequest(parts=[UserPromptPart(content="stale")])],
            )
            t_recent_idle = await store.create_thread(session, user_id="u1", agent_id="a1")
            t_old_running = await store.create_thread(session, user_id="u1", agent_id="a1")
            await store.claim_run(session, t_old_running.id)

            t_old_paused = await store.create_thread(session, user_id="u1", agent_id="a1")
            await store.claim_run(session, t_old_paused.id)
            await store.pause_for_approval(
                session,
                t_old_paused.id,
                pending=PendingApproval(
                    run_id="r2",
                    tool_calls=(PendingToolCall("c1", "tool", {}),),
                ),
            )

            await _backdate(session, t_old_idle.id, old)
            await _backdate(session, t_recent_idle.id, recent)
            await _backdate(session, t_old_running.id, old)
            await _backdate(session, t_old_paused.id, old)
            await session.commit()

            # Retention disabled when <= 0
            assert await purge_expired_threads(session, older_than_days=0, now=now) == 0
            assert await store.get_thread(session, t_old_idle.id) is not None

            # Only the old idle thread is purged (along with its messages)
            deleted = await purge_expired_threads(session, older_than_days=90, now=now)
            await session.commit()
            assert deleted == 1
            assert await store.get_thread(session, t_old_idle.id) is None
            assert await store.list_messages(session, t_old_idle.id) == []
            assert await store.get_thread(session, t_recent_idle.id) is not None
            assert await store.get_thread(session, t_old_running.id) is not None
            assert await store.get_thread(session, t_old_paused.id) is not None


@pytest.mark.asyncio
async def test_purge_expired_threads_all_tenants(thread_db):
    store = SqlModelThreadStore()
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    old = now - timedelta(days=120)

    for tenant_id in ("tenant-a", "tenant-b"):
        with tenant_scope(tenant_id):
            async with thread_db() as session:
                t = await store.create_thread(session, user_id="u1", agent_id="a1")
                await _backdate(session, t.id, old)
                await session.commit()

    summary = await purge_expired_threads_all_tenants(thread_db, older_than_days=90, now=now)
    assert summary == {"tenants": 2, "deleted": 2}


@pytest.mark.asyncio
async def test_purge_atomic_when_expired_thread_claimed_before_delete(thread_db):
    """A thread that transitions from idle to running before deletion survives with messages."""
    store = SqlModelThreadStore()
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    old = now - timedelta(days=120)

    with tenant_scope("t1"):
        async with thread_db() as session:
            claimed_thread = await store.create_thread(session, user_id="u1", agent_id="a1")
            idle_thread = await store.create_thread(session, user_id="u1", agent_id="a1")
            await store.append_messages(
                session,
                claimed_thread.id,
                run_id="r1",
                messages=[ModelRequest.user_text_prompt("hi")],
            )
            await store.append_messages(
                session,
                idle_thread.id,
                run_id="r2",
                messages=[ModelRequest.user_text_prompt("bye")],
            )
            await _backdate(session, claimed_thread.id, old)
            await _backdate(session, idle_thread.id, old)
            await session.commit()

        # Concurrent session claims the first expired thread right before purge runs.
        async with thread_db() as claim_session:
            await store.claim_run(claim_session, claimed_thread.id)
            await claim_session.commit()

        async with thread_db() as purge_session:
            deleted = await purge_expired_threads(purge_session, older_than_days=90, now=now)
            await purge_session.commit()
            assert deleted == 1
            assert await store.get_thread(purge_session, claimed_thread.id) is not None
            assert len(await store.list_messages(purge_session, claimed_thread.id)) == 1
            assert await store.get_thread(purge_session, idle_thread.id) is None
            assert await store.list_messages(purge_session, idle_thread.id) == []


def test_retention_celery_task_uses_host_default_queue():
    from sm_ai import task_config

    assert getattr(task_config, "QUEUES", None) is None
    assert task_config.PURGE_EXPIRED_THREADS not in task_config.TASK_ROUTES
    beat_entry = task_config.BEAT_SCHEDULE["ai-purge-expired-threads"]
    assert beat_entry["task"] == task_config.PURGE_EXPIRED_THREADS
    assert "queue" not in beat_entry.get("options", {})
    assert beat_entry["options"]["expires"] == task_config.PURGE_EXPIRES_SECONDS


def test_retention_celery_task_routes_to_custom_default_queue(monkeypatch):
    from background_tasks.core.config_guards import WorkerScope
    from background_tasks.core.settings import BackgroundTasksSettings
    from background_tasks.worker.celery_app import build_celery
    from background_tasks.worker.task_routing import load_task_configs, select_packages
    from celery import _state as celery_state
    from sm_ai import task_config

    monkeypatch.delenv("SM_BG_TASKS_CELERY_OVERRIDES", raising=False)
    monkeypatch.delenv("SM_BG_TASKS_TASK_ROUTES_OVERRIDE", raising=False)
    settings = BackgroundTasksSettings(
        task_default_queue="custom_default",
        task_routes_override={},
    )
    configs = load_task_configs(["sm_ai"])

    assert configs["sm_ai"].queues is None
    assert select_packages(
        ["sm_ai"], configs, settings, scope=WorkerScope(queues=frozenset({"custom_default"}))
    ) == ["sm_ai"]
    assert (
        select_packages(
            ["sm_ai"], configs, settings, scope=WorkerScope(queues=frozenset({"celery"}))
        )
        == []
    )

    previous_app = celery_state.get_current_app()
    celery = build_celery(settings)
    try:
        beat_entry = celery.conf.beat_schedule["ai-purge-expired-threads"]
        assert beat_entry["task"] == task_config.PURGE_EXPIRED_THREADS
        assert "queue" not in beat_entry.get("options", {})
        routed = celery.amqp.router.route(dict(beat_entry["options"]), beat_entry["task"])
        assert routed["queue"].name == "custom_default"
    finally:
        previous_app.set_current()
        celery.close()
