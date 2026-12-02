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
        "approvals": [
            {
                "interrupt_id": f"{pending.run_id}:{tc.tool_call_id}",
                "tool_call_id": tc.tool_call_id,
                "tool_name": tc.tool_name,
                "args": dict(tc.args),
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
        calls.append(
            PendingToolCall(
                tool_call_id=str(item.get("tool_call_id") or ""),
                tool_name=str(item.get("tool_name") or ""),
                args=dict(raw_args) if isinstance(raw_args, Mapping) else {},
            )
        )
    return PendingApproval(run_id=run_id, tool_calls=tuple(calls))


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

    async def claim_run(self, thread_id: str, *, expect_status: str = "idle") -> ThreadRecord:
        status: Literal["idle", "running", "awaiting_approval"] = (
            "awaiting_approval" if expect_status == "awaiting_approval" else "idle"
        )
        async with self._session(write=True) as session:
            return await self._store.claim_run(
                session, thread_id, expected_status=status, user_id=self._user_id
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


def format_pending_approvals(pending: PendingApproval | None) -> list[dict[str, Any]]:
    """Format server-owned pending approvals as TanStack AI interrupt descriptors."""
    if pending is None:
        return []
    return [
        {
            "interruptId": f"{pending.run_id}:{tc.tool_call_id}",
            "toolCallId": tc.tool_call_id,
            "toolName": tc.tool_name,
            "args": dict(tc.args),
            "runId": pending.run_id,
        }
        for tc in pending.tool_calls
    ]


def _extract_ui_parts(payload: Mapping[str, Any]) -> tuple[str, list[dict[str, Any]], str]:
    kind = str(payload.get("kind") or "")
    raw_parts = payload.get("parts") or ()
    role = "assistant" if kind == "response" else "user"
    ui_parts: list[dict[str, Any]] = []
    text_chunks: list[str] = []

    for part in raw_parts:
        if not isinstance(part, Mapping):
            continue
        pkind = str(part.get("part_kind") or "")
        if pkind == "user-prompt":
            content = part.get("content")
            if isinstance(content, str):
                ui_parts.append({"type": "text", "content": content})
                text_chunks.append(content)
            elif isinstance(content, list):
                for item in content:
                    if isinstance(item, str):
                        ui_parts.append({"type": "text", "content": item})
                        text_chunks.append(item)
                    elif isinstance(item, Mapping):
                        ui_parts.append(dict(item))
        elif pkind == "text":
            text = str(part.get("content") or "")
            ui_parts.append({"type": "text", "content": text})
            text_chunks.append(text)
        elif pkind == "tool-call":
            ui_parts.append(
                {
                    "type": "tool-call",
                    "toolCallId": str(part.get("tool_call_id") or ""),
                    "toolName": str(part.get("tool_name") or ""),
                    "args": part.get("args"),
                }
            )
        elif pkind == "tool-return":
            role = "tool" if not text_chunks else role
            ui_parts.append(
                {
                    "type": "tool-result",
                    "toolCallId": str(part.get("tool_call_id") or ""),
                    "toolName": str(part.get("tool_name") or ""),
                    "content": part.get("content"),
                }
            )
    return role, ui_parts, "\n".join(text_chunks)


def format_ui_messages(records: Sequence[MessageRecord]) -> list[dict[str, Any]]:
    """Convert persisted ``MessageRecord`` rows into UI-friendly message objects."""
    formatted: list[dict[str, Any]] = []
    for rec in records:
        role, parts, content = _extract_ui_parts(rec.payload)
        formatted.append(
            {
                "id": rec.id,
                "seq": rec.seq,
                "run_id": rec.run_id,
                "role": role,
                "content": content,
                "parts": parts,
                "input_tokens": rec.input_tokens,
                "output_tokens": rec.output_tokens,
                "model_name": rec.model_name,
                "created_at": rec.created_at.isoformat(),
            }
        )
    return formatted
