"""Row-to-record mappers and low-level row lookup for the SQLModel Thread Store."""

from __future__ import annotations

from typing import cast

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_ai.core.tenancy import bound_tenant
from sm_ai.models.thread import AiMessage, AiThread
from sm_ai.threads.protocol import (
    MessageRecord,
    PendingApproval,
    ThreadRecord,
    ThreadStatus,
)


async def fetch_thread_row(
    session: AsyncSession,
    thread_id: str,
    *,
    user_id: str | None = None,
    populate_existing: bool = False,
) -> AiThread | None:
    """Fetch an :class:`AiThread` row scoped to the bound tenant (and optional user)."""
    tenant_id = bound_tenant()
    stmt = select(AiThread).where(
        col(AiThread.id) == thread_id,
        col(AiThread.tenant_id) == tenant_id,
    )
    if user_id is not None:
        stmt = stmt.where(col(AiThread.user_id) == user_id)
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    return (await session.execute(stmt)).scalar_one_or_none()


def to_thread_record(row: AiThread) -> ThreadRecord:
    """Convert an :class:`AiThread` ORM row into an immutable :class:`ThreadRecord`."""
    pending = (
        PendingApproval.from_dict(row.pending_approval_json)
        if row.pending_approval_json is not None
        else None
    )
    return ThreadRecord(
        id=row.id,
        tenant_id=row.tenant_id or "",
        user_id=row.user_id,
        agent_id=row.agent_id,
        scope_type=row.scope_type,
        scope_id=row.scope_id,
        title=row.title,
        status=cast(ThreadStatus, row.status),
        cancel_requested_at=row.cancel_requested_at,
        pending_approval=pending,
        total_input_tokens=row.total_input_tokens,
        total_output_tokens=row.total_output_tokens,
        total_requests=row.total_requests,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def to_message_record(row: AiMessage) -> MessageRecord:
    """Convert an :class:`AiMessage` ORM row into an immutable :class:`MessageRecord`."""
    return MessageRecord(
        id=row.id,
        thread_id=row.thread_id,
        seq=row.seq,
        run_id=row.run_id,
        payload=dict(row.payload_json),
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        model_name=row.model_name,
        created_at=row.created_at,
    )
