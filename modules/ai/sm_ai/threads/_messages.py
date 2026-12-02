"""Message persistence helpers for :class:`~sm_ai.threads.store.SqlModelThreadStore`."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic_ai.messages import ModelMessage
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_ai.core.tenancy import bound_tenant
from sm_ai.models.thread import AiMessage, utcnow
from sm_ai.threads._mappers import to_message_record
from sm_ai.threads.protocol import MessageRecord
from sm_ai.threads.serialization import deserialize_messages, serialize_messages


async def append_thread_messages(
    session: AsyncSession,
    thread_id: str,
    *,
    run_id: str,
    messages: Sequence[ModelMessage],
    input_tokens: int = 0,
    output_tokens: int = 0,
    model_name: str = "",
) -> list[MessageRecord]:
    """Serialize and append ``messages`` to ``thread_id`` with monotonic ``seq``."""
    tenant_id = bound_tenant()
    if not messages:
        return []
    payloads = serialize_messages(messages)
    max_seq_stmt = select(func.max(col(AiMessage.seq))).where(
        col(AiMessage.tenant_id) == tenant_id,
        col(AiMessage.thread_id) == thread_id,
    )
    current_max = (await session.execute(max_seq_stmt)).scalar_one_or_none()
    next_seq = (current_max or 0) + 1
    now = utcnow()
    rows: list[AiMessage] = []
    last_index = len(payloads) - 1
    for idx, payload in enumerate(payloads):
        row = AiMessage(
            tenant_id=tenant_id,
            thread_id=thread_id,
            seq=next_seq + idx,
            run_id=run_id,
            payload_json=payload,
            input_tokens=input_tokens if idx == last_index else 0,
            output_tokens=output_tokens if idx == last_index else 0,
            model_name=model_name[:128],
            created_at=now,
        )
        session.add(row)
        rows.append(row)
    await session.flush()
    return [to_message_record(row) for row in rows]


async def list_thread_messages(
    session: AsyncSession,
    thread_id: str,
) -> list[MessageRecord]:
    """Return all persisted message records for ``thread_id`` ordered by ``seq``."""
    tenant_id = bound_tenant()
    stmt = (
        select(AiMessage)
        .where(
            col(AiMessage.tenant_id) == tenant_id,
            col(AiMessage.thread_id) == thread_id,
        )
        .order_by(col(AiMessage.seq).asc())
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [to_message_record(row) for row in rows]


async def load_thread_history(
    session: AsyncSession,
    thread_id: str,
) -> list[ModelMessage]:
    """Load and deserialize full Pydantic AI message history for ``thread_id``."""
    records = await list_thread_messages(session, thread_id)
    return deserialize_messages([record.payload for record in records])
