"""Tests for SqlModelThreadStore CRUD, concurrency, approvals, cancel, and tenancy."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
from sm_ai.core.tenancy import TenantUnbound, tenant_scope
from sm_ai.models.thread import AiThread
from sm_ai.threads.protocol import (
    THREAD_STATUS_AWAITING_APPROVAL,
    THREAD_STATUS_IDLE,
    THREAD_STATUS_RUNNING,
    PendingApproval,
    PendingToolCall,
    ThreadBusyError,
    ThreadNotFoundError,
    ThreadStore,
)
from sm_ai.threads.store import SqlModelThreadStore
from sqlmodel import select


@pytest.mark.asyncio
async def test_thread_crud_and_message_history(thread_db):
    store = SqlModelThreadStore()
    assert isinstance(store, ThreadStore)

    with tenant_scope("tenant-a"):
        async with thread_db() as session:
            t1 = await store.create_thread(
                session,
                user_id="user-1",
                agent_id="demo.agent",
                scope_type="campaign",
                scope_id="42",
                title="First thread",
            )
            t2 = await store.create_thread(
                session,
                user_id="user-1",
                agent_id="other.agent",
                title="Second thread",
            )
            await session.commit()

            fetched = await store.get_thread(session, t1.id, user_id="user-1")
            assert fetched is not None
            assert fetched.title == "First thread"
            assert fetched.status == THREAD_STATUS_IDLE
            assert await store.get_thread(session, t1.id, user_id="user-2") is None

            all_u1 = await store.list_threads(session, user_id="user-1")
            assert {t.id for t in all_u1} == {t1.id, t2.id}

            scoped = await store.list_threads(
                session,
                user_id="user-1",
                agent_id="demo.agent",
                scope_type="campaign",
                scope_id="42",
            )
            assert [t.id for t in scoped] == [t1.id]

            msgs = await store.append_messages(
                session,
                t1.id,
                run_id="run-1",
                messages=[
                    ModelRequest(parts=[UserPromptPart(content="Hello")]),
                    ModelResponse(parts=[TextPart(content="Hi there")]),
                ],
                input_tokens=15,
                output_tokens=25,
                model_name="claude-test",
            )
            assert [m.seq for m in msgs] == [1, 2]
            assert msgs[0].input_tokens == 0
            assert msgs[1].input_tokens == 15
            assert msgs[1].output_tokens == 25

            more = await store.append_messages(
                session,
                t1.id,
                run_id="run-2",
                messages=[ModelRequest(parts=[UserPromptPart(content="Follow-up")])],
            )
            assert [m.seq for m in more] == [3]

            history = await store.load_history(session, t1.id)
            assert len(history) == 3
            assert history[0].parts[0].content == "Hello"
            assert history[1].parts[0].content == "Hi there"
            assert history[2].parts[0].content == "Follow-up"

            assert await store.delete_thread(session, t1.id, user_id="user-2") is False
            assert await store.delete_thread(session, t1.id, user_id="user-1") is True
            assert await store.get_thread(session, t1.id) is None
            assert await store.list_messages(session, t1.id) == []


@pytest.mark.asyncio
async def test_atomic_claim_run_prevents_concurrent_runs(thread_db):
    store = SqlModelThreadStore()
    with tenant_scope("tenant-a"):
        async with thread_db() as session:
            thread = await store.create_thread(session, user_id="u1", agent_id="a1")
            await session.commit()

        async with thread_db() as s1, thread_db() as s2:
            claimed = await store.claim_run(s1, thread.id, user_id="u1")
            await s1.commit()
            assert claimed.status == THREAD_STATUS_RUNNING

            with pytest.raises(ThreadBusyError):
                await store.claim_run(s2, thread.id, user_id="u1")

            with pytest.raises(ThreadNotFoundError):
                await store.claim_run(s2, "nonexistent-id", user_id="u1")


@pytest.mark.asyncio
async def test_approval_pause_resume_and_usage_accumulation(thread_db):
    store = SqlModelThreadStore()
    expires = datetime.now(UTC) + timedelta(minutes=15)
    pending = PendingApproval(
        run_id="run-1",
        tool_calls=(
            PendingToolCall(
                tool_call_id="call_abc",
                tool_name="delete_annotation",
                args={"annotation_id": 7},
            ),
        ),
        expires_at=expires,
    )

    with tenant_scope("tenant-a"):
        async with thread_db() as session:
            thread = await store.create_thread(session, user_id="u1", agent_id="a1")
            await store.claim_run(session, thread.id)

            paused = await store.pause_for_approval(
                session,
                thread.id,
                pending=pending,
                input_tokens=100,
                output_tokens=40,
                requests=1,
            )
            assert paused.status == THREAD_STATUS_AWAITING_APPROVAL
            assert paused.pending_approval is not None
            assert paused.pending_approval.run_id == "run-1"
            assert paused.pending_approval.tool_calls[0].tool_call_id == "call_abc"
            assert paused.total_input_tokens == 100
            assert paused.total_output_tokens == 40
            assert paused.total_requests == 1

            # Normal idle claim must fail while awaiting approval
            with pytest.raises(ThreadBusyError):
                await store.claim_run(session, thread.id, expected_status=THREAD_STATUS_IDLE)

            # Resume claim succeeds with awaiting_approval
            resumed = await store.claim_run(
                session, thread.id, expected_status=THREAD_STATUS_AWAITING_APPROVAL
            )
            assert resumed.status == THREAD_STATUS_RUNNING

            finished = await store.finish_run(
                session,
                thread.id,
                input_tokens=50,
                output_tokens=20,
                requests=1,
                title="Resolved thread",
            )
            assert finished.status == THREAD_STATUS_IDLE
            assert finished.pending_approval is None
            assert finished.title == "Resolved thread"
            assert finished.total_input_tokens == 150
            assert finished.total_output_tokens == 60
            assert finished.total_requests == 2


@pytest.mark.asyncio
async def test_cancel_flag_lifecycle(thread_db):
    store = SqlModelThreadStore()
    with tenant_scope("tenant-a"):
        async with thread_db() as session:
            thread = await store.create_thread(session, user_id="u1", agent_id="a1")
            await store.claim_run(session, thread.id)
            assert await store.is_cancel_requested(session, thread.id) is False

            assert await store.request_cancel(session, thread.id, user_id="wrong-user") is False
            assert await store.request_cancel(session, thread.id, user_id="u1") is True
            assert await store.is_cancel_requested(session, thread.id) is True

            await store.finish_run(session, thread.id)
            assert await store.is_cancel_requested(session, thread.id) is False


@pytest.mark.asyncio
async def test_fail_closed_guard_and_cross_tenant_isolation(thread_db):
    store = SqlModelThreadStore()

    # Unbound ORM read and store write fail closed with TenantUnbound
    async with thread_db() as session:
        with pytest.raises(TenantUnbound):
            await session.execute(select(AiThread))
        with pytest.raises(TenantUnbound):
            await store.create_thread(session, user_id="u1", agent_id="a1")

    with tenant_scope("tenant-a"):
        async with thread_db() as session:
            thread_a = await store.create_thread(session, user_id="u1", agent_id="a1")
            await session.commit()

    with tenant_scope("tenant-b"):
        async with thread_db() as session:
            assert await store.get_thread(session, thread_a.id) is None
            assert await store.list_threads(session, user_id="u1") == []
            assert await store.delete_thread(session, thread_a.id) is False
            assert await store.request_cancel(session, thread_a.id) is False
            with pytest.raises(ThreadNotFoundError):
                await store.claim_run(session, thread_a.id)


@pytest.mark.asyncio
async def test_claim_run_atomically_checks_expected_pending_run_id(thread_db):
    store = SqlModelThreadStore()
    with tenant_scope("tenant-a"):
        async with thread_db() as session:
            thread = await store.create_thread(session, user_id="u1", agent_id="a1")
            await store.claim_run(session, thread.id)
            await store.pause_for_approval(
                session,
                thread.id,
                pending=PendingApproval(
                    run_id="run-B",
                    tool_calls=(
                        PendingToolCall(
                            tool_call_id="tc-1",
                            tool_name="publish",
                            args={"id": "B"},
                            metadata={"risk": "high"},
                        ),
                    ),
                    turn_requests=1,
                    turn_tokens=42,
                ),
            )
            await session.commit()

            # Stale run-A cannot claim run-B's paused thread.
            with pytest.raises(ThreadBusyError):
                await store.claim_run(
                    session,
                    thread.id,
                    expected_status=THREAD_STATUS_AWAITING_APPROVAL,
                    expected_pending_run_id="run-A",
                )
            still_paused = await store.get_thread(session, thread.id)
            assert still_paused is not None
            assert still_paused.status == THREAD_STATUS_AWAITING_APPROVAL
            assert still_paused.pending_approval is not None
            assert still_paused.pending_approval.run_id == "run-B"
            assert still_paused.pending_approval.tool_calls[0].metadata == {"risk": "high"}
            assert still_paused.pending_approval.turn_requests == 1
            assert still_paused.pending_approval.turn_tokens == 42

            # Matching run-B claims cleanly.
            claimed = await store.claim_run(
                session,
                thread.id,
                expected_status=THREAD_STATUS_AWAITING_APPROVAL,
                expected_pending_run_id="run-B",
            )
            assert claimed.status == THREAD_STATUS_RUNNING
