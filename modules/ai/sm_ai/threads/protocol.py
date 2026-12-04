"""Thread Store protocol, domain records, and errors."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Literal, Protocol, runtime_checkable

from pydantic_ai.messages import ModelMessage
from sqlalchemy.ext.asyncio import AsyncSession

ThreadStatus = Literal["idle", "running", "awaiting_approval"]

THREAD_STATUS_IDLE: Final[ThreadStatus] = "idle"
THREAD_STATUS_RUNNING: Final[ThreadStatus] = "running"
THREAD_STATUS_AWAITING_APPROVAL: Final[ThreadStatus] = "awaiting_approval"


class ThreadBusyError(RuntimeError):
    """Raised when a thread already has an active run or unexpected status."""


class ThreadNotFoundError(LookupError):
    """Raised when a thread does not exist in the bound tenant (or for the user)."""


@dataclass(frozen=True, slots=True)
class PendingToolCall:
    """One deferred tool call awaiting explicit user approval."""

    tool_call_id: str
    tool_name: str
    args: dict[str, Any]
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_call_id": self.tool_call_id,
            "tool_name": self.tool_name,
            "args": dict(self.args),
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PendingToolCall:
        raw_args = data.get("args")
        raw_meta = data.get("metadata")
        return cls(
            tool_call_id=str(data["tool_call_id"]),
            tool_name=str(data["tool_name"]),
            args=dict(raw_args) if isinstance(raw_args, Mapping) else {},
            metadata=dict(raw_meta) if isinstance(raw_meta, Mapping) else {},
        )


@dataclass(frozen=True, slots=True)
class PendingApproval:
    """Server-owned approval state persisted while a thread is paused."""

    run_id: str
    tool_calls: tuple[PendingToolCall, ...]
    expires_at: datetime | None = None
    deferred_requests_json: dict[str, Any] | None = None
    turn_requests: int = 0
    turn_tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "run_id": self.run_id,
            "tool_calls": [tc.to_dict() for tc in self.tool_calls],
            "turn_requests": self.turn_requests,
            "turn_tokens": self.turn_tokens,
        }
        if self.expires_at is not None:
            payload["expires_at"] = self.expires_at.isoformat()
        if self.deferred_requests_json is not None:
            payload["deferred_requests_json"] = self.deferred_requests_json
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PendingApproval:
        raw_calls = data.get("tool_calls") or ()
        expires_raw = data.get("expires_at")
        expires_at = datetime.fromisoformat(expires_raw) if isinstance(expires_raw, str) else None
        deferred = data.get("deferred_requests_json")
        return cls(
            run_id=str(data["run_id"]),
            tool_calls=tuple(PendingToolCall.from_dict(item) for item in raw_calls),
            expires_at=expires_at,
            deferred_requests_json=dict(deferred) if isinstance(deferred, Mapping) else None,
            turn_requests=int(data.get("turn_requests") or 0),
            turn_tokens=int(data.get("turn_tokens") or 0),
        )


@dataclass(frozen=True, slots=True)
class ThreadRecord:
    """Read model for a persisted conversation thread."""

    id: str
    tenant_id: str
    user_id: str
    agent_id: str
    scope_type: str | None
    scope_id: str | None
    title: str
    status: ThreadStatus
    cancel_requested_at: datetime | None
    pending_approval: PendingApproval | None
    total_input_tokens: int
    total_output_tokens: int
    total_requests: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class MessageRecord:
    """Read model for a persisted serialized ``ModelMessage``."""

    id: str
    thread_id: str
    seq: int
    run_id: str
    payload: dict[str, Any]
    input_tokens: int
    output_tokens: int
    model_name: str
    created_at: datetime


@runtime_checkable
class ThreadStore(Protocol):
    """Protocol for server-side AI thread persistence."""

    async def create_thread(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        agent_id: str,
        scope_type: str | None = None,
        scope_id: str | None = None,
        title: str = "",
    ) -> ThreadRecord: ...

    async def get_thread(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        user_id: str | None = None,
    ) -> ThreadRecord | None: ...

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
    ) -> list[ThreadRecord]: ...

    async def delete_thread(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        user_id: str | None = None,
    ) -> bool: ...

    async def update_thread_title(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        user_id: str | None = None,
        title: str,
    ) -> ThreadRecord | None: ...

    async def claim_run(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        expected_status: ThreadStatus = THREAD_STATUS_IDLE,
        expected_pending_run_id: str | None = None,
        user_id: str | None = None,
    ) -> ThreadRecord: ...

    async def finish_run(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        requests: int = 0,
        title: str | None = None,
    ) -> ThreadRecord: ...

    async def pause_for_approval(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        pending: PendingApproval,
        input_tokens: int = 0,
        output_tokens: int = 0,
        requests: int = 0,
    ) -> ThreadRecord: ...

    async def request_cancel(
        self,
        session: AsyncSession,
        thread_id: str,
        *,
        user_id: str | None = None,
    ) -> bool: ...

    async def is_cancel_requested(
        self,
        session: AsyncSession,
        thread_id: str,
    ) -> bool: ...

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
    ) -> list[MessageRecord]: ...

    async def load_history(
        self,
        session: AsyncSession,
        thread_id: str,
    ) -> list[ModelMessage]: ...

    async def list_messages(
        self,
        session: AsyncSession,
        thread_id: str,
    ) -> list[MessageRecord]: ...
