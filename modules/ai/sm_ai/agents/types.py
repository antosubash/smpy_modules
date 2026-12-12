"""Core types, errors, and request context for the AI agent runtime."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from sm_ai.core.constants import ModelTier
from sm_ai.core.errors import AiError

if TYPE_CHECKING:
    from pydantic_ai import Agent, BinaryContent
    from pydantic_ai.messages import ModelMessage

AgentErrorCode = Literal[
    "ai_not_configured",
    "quota_exceeded",
    "usage_limit_exceeded",
    "thread_busy",
    "approval_invalid",
    "cancelled",
    "ai_error",
]

_ERROR_HTTP_STATUS: dict[AgentErrorCode, int] = {
    "ai_not_configured": 503,
    "quota_exceeded": 402,
    "usage_limit_exceeded": 429,
    "thread_busy": 409,
    "approval_invalid": 409,
    "cancelled": 499,
    "ai_error": 502,
}


class AgentRuntimeError(AiError):
    """Normalized runtime error with a stable machine-readable code."""

    def __init__(
        self,
        code: AgentErrorCode,
        message: str | None = None,
        *,
        status_code: int | None = None,
    ) -> None:
        self.code: AgentErrorCode = code
        self.message: str = message or code
        self.status_code: int = status_code if status_code is not None else _ERROR_HTTP_STATUS[code]
        super().__init__(self.message)


@dataclass(frozen=True, slots=True)
class AttachmentInput:
    """User-supplied attachment: inline base64 image or consumer file reference."""

    kind: Literal["inline", "ref"]
    media_type: str = ""
    data_base64: str = ""
    ref: str = ""
    filename: str | None = None


@dataclass(frozen=True, slots=True)
class ApprovalDecision:
    """User decision(s) resuming a paused HITL tool approval run."""

    run_id: str
    decisions: dict[str, bool]
    denial_reasons: dict[str, str] = field(default_factory=dict)
    override_args: dict[str, dict[str, Any]] = field(default_factory=dict)


class CustomEventEmitter:
    """Async queue-backed emitter for consumer domain events during streaming."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    async def emit(self, name: str, value: Any = None) -> None:
        """Enqueue a custom event to be streamed as an AG-UI ``CUSTOM`` chunk."""
        await self._queue.put((name, value))

    def emit_nowait(self, name: str, value: Any = None) -> None:
        """Non-blocking variant for synchronous tools."""
        self._queue.put_nowait((name, value))

    def drain_nowait(self) -> list[tuple[str, Any]]:
        """Return all currently queued events without waiting."""
        items: list[tuple[str, Any]] = []
        while True:
            try:
                items.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                return items

    async def get(self) -> tuple[str, Any]:
        """Await the next custom event."""
        return await self._queue.get()

    def empty(self) -> bool:
        return self._queue.empty()


@dataclass(slots=True)
class AiRequestContext:
    """Per-request principal, scope, and untrusted UI metadata passed to agents."""

    tenant_id: str
    user_id: str
    roles: frozenset[str] = field(default_factory=frozenset)
    permissions: frozenset[str] = field(default_factory=frozenset)
    scope_type: str | None = None
    scope_id: str | None = None
    session: Any = None
    request_metadata: dict[str, Any] = field(default_factory=dict)
    custom_events: CustomEventEmitter | None = None


AttachmentResolver = Callable[[AiRequestContext, str], Awaitable["BinaryContent"]]
ScopeAuthorizer = Callable[[AiRequestContext, str | None, str | None], Awaitable[bool]]


@dataclass(frozen=True, slots=True)
class AgentDefinition[DepsT]:
    """Registration descriptor for a consumer-owned Pydantic AI agent."""

    id: str
    title: str
    agent: Agent[DepsT, Any]
    deps_factory: Callable[[AiRequestContext], Awaitable[DepsT] | DepsT]
    tier: ModelTier = "chat"
    required_permissions: tuple[str, ...] = ()
    required_roles: tuple[str, ...] = ()
    authorize_scope: ScopeAuthorizer | None = None
    attachment_resolver: AttachmentResolver | None = None
    max_requests: int | None = None
    max_tokens: int | None = None
    thread_url: Callable[[str], str | None] | None = None


@dataclass(frozen=True, slots=True)
class PendingApprovalItem:
    """One server-owned tool call awaiting explicit user approval."""

    interrupt_id: str
    tool_call_id: str
    tool_name: str
    args: dict[str, Any]
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AiRunResult:
    """Result of one agent turn (completed or paused for tool approval)."""

    run_id: str
    output: Any
    status: Literal["completed", "awaiting_approval"]
    input_tokens: int = 0
    output_tokens: int = 0
    requests: int = 0
    model_name: str = ""
    pending_approvals: tuple[PendingApprovalItem, ...] = ()
    new_messages: list[Any] = field(default_factory=list)
    all_messages: list[Any] = field(default_factory=list)


@runtime_checkable
class ThreadStoreProtocol(Protocol):
    """Structural protocol for thread persistence used by the agent runtime."""

    async def get_thread(self, thread_id: str) -> Any: ...

    async def claim_run(
        self,
        thread_id: str,
        *,
        expect_status: str = "idle",
        expected_pending_run_id: str | None = None,
    ) -> Any: ...

    async def finish_run(
        self,
        thread_id: str,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        requests: int = 0,
    ) -> Any: ...

    async def pause_for_approval(
        self,
        thread_id: str,
        *,
        pending_approval: dict[str, Any],
        input_tokens: int = 0,
        output_tokens: int = 0,
        requests: int = 0,
    ) -> Any: ...

    async def is_cancel_requested(self, thread_id: str) -> bool: ...

    async def load_history(self, thread_id: str) -> list[ModelMessage]: ...

    async def append_messages(
        self,
        thread_id: str,
        *,
        run_id: str,
        messages: Sequence[ModelMessage],
        input_tokens: int = 0,
        output_tokens: int = 0,
        model_name: str = "",
    ) -> Any: ...
