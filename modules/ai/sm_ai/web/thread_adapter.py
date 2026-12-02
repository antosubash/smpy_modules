"""Session-scoped adapter bridging ``ThreadStore`` to the agent runtime + UI formatters."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal

from pydantic_ai.messages import ModelMessage
from sqlalchemy.ext.asyncio import AsyncSession

from sm_ai.core import tenancy
from sm_ai.threads.protocol import (
    MessageRecord,
    PendingApproval,
    PendingToolCall,
    ThreadRecord,
    ThreadStatus,
    ThreadStore,
)
from sm_ai.web._thread_format import (
    format_pending_approvals as format_pending_approvals,
)
from sm_ai.web._thread_format import (
    format_ui_messages as format_ui_messages,
)


@dataclass(frozen=True, slots=True)
class _RuntimeThreadView:
    """Runtime-compatible view of ``ThreadRecord`` with ``pending_approval_json``."""

    id: str
    status: ThreadStatus
    pending_approval_json: dict[str, Any] | None


def _pending_to_runtime_dict(pending: PendingApproval | None) -> dict[str, Any] | None:
    if pending is None:
        return None
    return {
        "run_id": pending.run_id,
        "turn_requests": pending.turn_requests,
        "turn_tokens": pending.turn_tokens,
        "approvals": [
            {
                "interrupt_id": f"{pending.run_id}:{tc.tool_call_id}",
                "tool_call_id": tc.tool_call_id,
                "tool_name": tc.tool_name,
                "args": dict(tc.args),
                "metadata": dict(tc.metadata),
            }
            for tc in pending.tool_calls
        ],
    }


def _runtime_dict_to_pending(payload: Mapping[str, Any]) -> PendingApproval:
    run_id = str(payload.get("run_id") or "")
    raw_items = payload.get("approvals") or payload.get("tool_calls") or ()
    calls: list[PendingToolCall] = []
    for item in raw_items:
        if not isinstance(item, Mapping):
            continue
        raw_args = item.get("args")
        raw_meta = item.get("metadata")
        calls.append(
            PendingToolCall(
                tool_call_id=str(item.get("tool_call_id") or ""),
                tool_name=str(item.get("tool_name") or ""),
                args=dict(raw_args) if isinstance(raw_args, Mapping) else {},
                metadata=dict(raw_meta) if isinstance(raw_meta, Mapping) else {},
            )
        )
    return PendingApproval(
        run_id=run_id,
        tool_calls=tuple(calls),
        turn_requests=int(payload.get("turn_requests") or 0),
        turn_tokens=int(payload.get("turn_tokens") or 0),
    )


class SessionThreadStoreAdapter:
    """Adapts a session-taking ``ThreadStore`` to the runtime's ``ThreadStoreProtocol``.

    Each operation runs in its own short-lived transaction (when ``session_factory``
    is available) under ``tenancy.tenant_scope`` so ``claim_run`` commits before
    streaming begins, ``is_cancel_requested`` sees concurrent cancels, and writes
    succeed inside a ``StreamingResponse`` generator after the handler returns.
    """

    def __init__(
        self,
        store: ThreadStore,
        *,
        tenant_id: str,
        user_id: str,
        session_factory: Callable[[], AsyncSession] | None = None,
        fallback_session: AsyncSession | None = None,
    ) -> None:
        self._store = store
        self._tenant_id = tenant_id
        self._user_id = user_id
        self._session_factory = session_factory
        self._fallback_session = fallback_session

    @asynccontextmanager
    async def _session(self, *, write: bool) -> AsyncIterator[AsyncSession]:
        with tenancy.tenant_scope(self._tenant_id):
            if self._session_factory is not None:
                async with self._session_factory() as session:
                    try:
                        yield session
                        if write:
                            await session.commit()
                    except Exception:
                        await session.rollback()
                        raise
            else:
                assert self._fallback_session is not None
                yield self._fallback_session
                if write:
                    await self._fallback_session.commit()

    async def get_thread(self, thread_id: str) -> _RuntimeThreadView | None:
        async with self._session(write=False) as session:
            rec: ThreadRecord | None = await self._store.get_thread(
                session, thread_id, user_id=self._user_id
            )
            if rec is None:
                return None
            return _RuntimeThreadView(
                id=rec.id,
                status=rec.status,
                pending_approval_json=_pending_to_runtime_dict(rec.pending_approval),
            )

    async def claim_run(
        self,
        thread_id: str,
        *,
        expect_status: str = "idle",
        expected_pending_run_id: str | None = None,
    ) -> _RuntimeThreadView:
        status: Literal["idle", "running", "awaiting_approval"] = (
            "awaiting_approval" if expect_status == "awaiting_approval" else "idle"
        )
        async with self._session(write=True) as session:
            rec = await self._store.claim_run(
                session,
                thread_id,
                expected_status=status,
                expected_pending_run_id=expected_pending_run_id,
                user_id=self._user_id,
            )
            return _RuntimeThreadView(
                id=rec.id,
                status=rec.status,
                pending_approval_json=_pending_to_runtime_dict(rec.pending_approval),
            )

    async def finish_run(
        self,
        thread_id: str,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        requests: int = 0,
    ) -> ThreadRecord:
        async with self._session(write=True) as session:
            return await self._store.finish_run(
                session,
                thread_id,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                requests=requests,
            )

    async def pause_for_approval(
        self,
        thread_id: str,
        *,
        pending_approval: dict[str, Any],
        input_tokens: int = 0,
        output_tokens: int = 0,
        requests: int = 0,
    ) -> ThreadRecord:
        pending = _runtime_dict_to_pending(pending_approval)
        async with self._session(write=True) as session:
            return await self._store.pause_for_approval(
                session,
                thread_id,
                pending=pending,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                requests=requests,
            )

    async def is_cancel_requested(self, thread_id: str) -> bool:
        async with self._session(write=False) as session:
            return await self._store.is_cancel_requested(session, thread_id)

    async def load_history(self, thread_id: str) -> list[ModelMessage]:
        async with self._session(write=False) as session:
            return await self._store.load_history(session, thread_id)

    async def append_messages(
        self,
        thread_id: str,
        *,
        run_id: str,
        messages: Sequence[ModelMessage],
        input_tokens: int = 0,
        output_tokens: int = 0,
        model_name: str = "",
    ) -> list[MessageRecord]:
        async with self._session(write=True) as session:
            return await self._store.append_messages(
                session,
                thread_id,
                run_id=run_id,
                messages=messages,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                model_name=model_name,
            )
