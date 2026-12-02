"""Atomic thread-run claiming for SQLModelThreadStore (Postgres and SQLite)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from sqlalchemy import func, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_ai.core.tenancy import bound_tenant
from sm_ai.models.thread import AiThread, utcnow
from sm_ai.threads._mappers import fetch_thread_row, to_thread_record
from sm_ai.threads.protocol import (
    THREAD_STATUS_IDLE,
    THREAD_STATUS_RUNNING,
    ThreadBusyError,
    ThreadNotFoundError,
    ThreadRecord,
    ThreadStatus,
)


def _dialect_name(session: AsyncSession) -> str:
    bind = session.bind
    if bind is None:
        return ""
    return str(getattr(getattr(bind, "dialect", None), "name", "") or "")


def _matches_pending_run(pending_json: Any, expected_run_id: str) -> bool:
    return (
        isinstance(pending_json, Mapping)
        and str(pending_json.get("run_id") or "") == expected_run_id
    )


async def claim_thread_run(
    session: AsyncSession,
    thread_id: str,
    *,
    expected_status: ThreadStatus = THREAD_STATUS_IDLE,
    expected_pending_run_id: str | None = None,
    user_id: str | None = None,
) -> ThreadRecord:
    """Atomically transition a thread to ``running``.

    When ``expected_pending_run_id`` is provided, verifies both ``status`` and
    ``pending_approval_json.run_id`` inside the same atomic claim transaction
    (row-level ``FOR UPDATE`` on PostgreSQL; atomic conditional ``UPDATE`` with
    ``json_extract`` on SQLite).
    """
    tenant_id = bound_tenant()
    if expected_pending_run_id is not None and _dialect_name(session) == "postgresql":
        lock_stmt = (
            select(AiThread)
            .where(col(AiThread.id) == thread_id, col(AiThread.tenant_id) == tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if user_id is not None:
            lock_stmt = lock_stmt.where(col(AiThread.user_id) == user_id)
        locked = (await session.execute(lock_stmt)).scalar_one_or_none()
        if locked is None:
            raise ThreadNotFoundError(f"thread {thread_id!r} not found")
        if locked.status != expected_status or not _matches_pending_run(
            locked.pending_approval_json, expected_pending_run_id
        ):
            raise ThreadBusyError(
                f"thread {thread_id!r} is in status {locked.status!r} and does not match "
                f"expected pending run {expected_pending_run_id!r}"
            )
        locked.status = THREAD_STATUS_RUNNING
        locked.cancel_requested_at = None
        locked.updated_at = utcnow()
        await session.flush()
        return to_thread_record(locked)

    stmt = (
        update(AiThread)
        .where(
            col(AiThread.id) == thread_id,
            col(AiThread.tenant_id) == tenant_id,
            col(AiThread.status) == expected_status,
        )
        .values(status=THREAD_STATUS_RUNNING, cancel_requested_at=None, updated_at=utcnow())
    )
    if user_id is not None:
        stmt = stmt.where(col(AiThread.user_id) == user_id)
    if expected_pending_run_id is not None:
        stmt = stmt.where(
            func.json_extract(col(AiThread.pending_approval_json), "$.run_id")
            == expected_pending_run_id
        )
    result = cast(CursorResult[Any], await session.execute(stmt))
    if (result.rowcount or 0) == 0:
        existing = await fetch_thread_row(
            session, thread_id, user_id=user_id, populate_existing=True
        )
        if existing is None:
            raise ThreadNotFoundError(f"thread {thread_id!r} not found")
        raise ThreadBusyError(
            f"thread {thread_id!r} is in status {existing.status!r}, "
            f"expected {expected_status!r}"
        )
    await session.flush()
    row = await fetch_thread_row(session, thread_id, user_id=user_id, populate_existing=True)
    assert row is not None
    return to_thread_record(row)
