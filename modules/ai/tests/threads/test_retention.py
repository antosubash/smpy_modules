"""Tests for expired idle thread retention cleanup."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic_ai.messages import ModelRequest, UserPromptPart
from sm_ai.core.tenancy import tenant_scope
from sm_ai.models.thread import AiThread
from sm_ai.threads import (
    PendingApproval,
    PendingToolCall,
    SqlModelThreadStore,
    purge_expired_threads,
    purge_expired_threads_all_tenants,
)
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
