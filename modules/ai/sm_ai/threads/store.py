"""Built-in SQLModel implementation of :class:`~sm_ai.threads.protocol.ThreadStore`."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

from pydantic_ai.messages import ModelMessage
from sqlalchemy import delete, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_ai.core.tenancy import bound_tenant
from sm_ai.models.thread import AiMessage, AiThread, utcnow
from sm_ai.threads._mappers import fetch_thread_row, to_thread_record
from sm_ai.threads._messages import (
    append_thread_messages,
    list_thread_messages,
    load_thread_history,
)
from sm_ai.threads.protocol import (
    THREAD_STATUS_AWAITING_APPROVAL,
    THREAD_STATUS_IDLE,
    THREAD_STATUS_RUNNING,
    MessageRecord,
    PendingApproval,
    ThreadBusyError,
    ThreadNotFoundError,
    ThreadRecord,
    ThreadStatus,
)


class SqlModelThreadStore:
    """Multi-tenant SQLModel ThreadStore backed by ``ai_threads`` and ``ai_messages``."""

    async def create_thread(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        agent_id: str,
        scope_type: str | None = None,
        scope_id: str | None = None,
        title: str = "",
    ) -> ThreadRecord:
        tenant_id = bound_tenant()
        now = utcnow()
        row = AiThread(
            tenant_id=tenant_id,
            user_id=user_id,
            agent_id=agent_id,
            scope_type=scope_type,
            scope_id=scope_id,
            title=title[:255],
            status=THREAD_STATUS_IDLE,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        await session.flush()
        return to_thread_record(row)

    async def get_thread(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        user_id: str | None = None,
    ) -> ThreadRecord | None:
        row = await fetch_thread_row(session, thread_id, user_id=user_id)
        return to_thread_record(row) if row is not None else None

    async def list_threads(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        agent_id: str | None = None,
        scope_type: str | None = None,
        scope_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ThreadRecord]:
        tenant_id = bound_tenant()
        stmt = (
            select(AiThread)
            .where(col(AiThread.tenant_id) == tenant_id, col(AiThread.user_id) == user_id)
            .order_by(col(AiThread.updated_at).desc(), col(AiThread.id).desc())
            .limit(max(1, limit))
            .offset(max(0, offset))
        )
        if agent_id is not None:
            stmt = stmt.where(col(AiThread.agent_id) == agent_id)
        if scope_type is not None:
            stmt = stmt.where(col(AiThread.scope_type) == scope_type)
        if scope_id is not None:
            stmt = stmt.where(col(AiThread.scope_id) == scope_id)
        rows = (await session.execute(stmt)).scalars().all()
        return [to_thread_record(row) for row in rows]

    async def delete_thread(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        user_id: str | None = None,
    ) -> bool:
        tenant_id = bound_tenant()
        if await fetch_thread_row(session, thread_id, user_id=user_id) is None:
            return False
        await session.execute(
            delete(AiMessage).where(
                col(AiMessage.tenant_id) == tenant_id,
                col(AiMessage.thread_id) == thread_id,
            )
        )
        await session.execute(
            delete(AiThread).where(
                col(AiThread.tenant_id) == tenant_id,
                col(AiThread.id) == thread_id,
            )
        )
        await session.flush()
        return True

    async def claim_run(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        expected_status: ThreadStatus = THREAD_STATUS_IDLE,
        user_id: str | None = None,
    ) -> ThreadRecord:
        tenant_id = bound_tenant()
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

    async def _update_state(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        values: dict[str, Any],
    ) -> ThreadRecord:
        tenant_id = bound_tenant()
        stmt = (
            update(AiThread)
            .where(col(AiThread.id) == thread_id, col(AiThread.tenant_id) == tenant_id)
            .values(**values)
        )
        result = cast(CursorResult[Any], await session.execute(stmt))
        if (result.rowcount or 0) == 0:
            raise ThreadNotFoundError(f"thread {thread_id!r} not found")
        await session.flush()
        row = await fetch_thread_row(session, thread_id, populate_existing=True)
        assert row is not None
        return to_thread_record(row)

    async def finish_run(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        requests: int = 0,
        title: str | None = None,
    ) -> ThreadRecord:
        values: dict[str, Any] = {
            "status": THREAD_STATUS_IDLE,
            "cancel_requested_at": None,
            "pending_approval_json": None,
            "total_input_tokens": col(AiThread.total_input_tokens) + max(0, input_tokens),
            "total_output_tokens": col(AiThread.total_output_tokens) + max(0, output_tokens),
            "total_requests": col(AiThread.total_requests) + max(0, requests),
            "updated_at": utcnow(),
        }
        if title is not None:
            values["title"] = title[:255]
        return await self._update_state(session, thread_id, values=values)

    async def pause_for_approval(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        pending: PendingApproval,
        input_tokens: int = 0,
        output_tokens: int = 0,
        requests: int = 0,
    ) -> ThreadRecord:
        return await self._update_state(
            session,
            thread_id,
            values={
                "status": THREAD_STATUS_AWAITING_APPROVAL,
                "cancel_requested_at": None,
                "pending_approval_json": pending.to_dict(),
                "total_input_tokens": col(AiThread.total_input_tokens) + max(0, input_tokens),
                "total_output_tokens": col(AiThread.total_output_tokens) + max(0, output_tokens),
                "total_requests": col(AiThread.total_requests) + max(0, requests),
                "updated_at": utcnow(),
            },
        )

    async def request_cancel(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        user_id: str | None = None,
    ) -> bool:
        tenant_id = bound_tenant()
        now = utcnow()
        stmt = (
            update(AiThread)
            .where(col(AiThread.id) == thread_id, col(AiThread.tenant_id) == tenant_id)
            .values(cancel_requested_at=now, updated_at=now)
        )
        if user_id is not None:
            stmt = stmt.where(col(AiThread.user_id) == user_id)
        result = cast(CursorResult[Any], await session.execute(stmt))
        await session.flush()
        return (result.rowcount or 0) > 0

    async def is_cancel_requested(self, session: AsyncSession, thread_id: str) -> bool:
        tenant_id = bound_tenant()
        stmt = select(col(AiThread.cancel_requested_at)).where(
            col(AiThread.id) == thread_id,
            col(AiThread.tenant_id) == tenant_id,
        )
        return (await session.execute(stmt)).scalar_one_or_none() is not None

    async def append_messages(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        run_id: str,
        messages: Sequence[ModelMessage],
        input_tokens: int = 0,
        output_tokens: int = 0,
        model_name: str = "",
    ) -> list[MessageRecord]:
        return await append_thread_messages(
            session,
            thread_id,
            run_id=run_id,
            messages=messages,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model_name=model_name,
        )

    async def list_messages(self, session: AsyncSession, thread_id: str) -> list[MessageRecord]:
        return await list_thread_messages(session, thread_id)

    async def load_history(self, session: AsyncSession, thread_id: str) -> list[ModelMessage]:
        return await load_thread_history(session, thread_id)
