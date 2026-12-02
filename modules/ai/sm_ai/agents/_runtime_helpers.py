"""Internal guardrail, model-resolution, HITL verification, and error helpers."""

from __future__ import annotations

import inspect
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic_ai import (
    DeferredToolRequests,
    DeferredToolResults,
    ToolApproved,
    ToolDenied,
    UsageLimits,
)
from pydantic_ai.exceptions import (
    ModelAPIError,
    RunCancelled,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)

from sm_ai.agents.attachments import (
    DEFAULT_MAX_ATTACHMENT_BYTES,
    DEFAULT_MAX_ATTACHMENTS_PER_TURN,
)
from sm_ai.agents.types import (
    AgentDefinition,
    AgentRuntimeError,
    ApprovalDecision,
    ModelTier,
    PendingApprovalItem,
)
from sm_ai.contracts.errors import AiError

if TYPE_CHECKING:
    from pydantic_ai import Agent
    from pydantic_ai.models import Model


@dataclass(frozen=True, slots=True)
class RuntimeGuardrails:
    """Resolved per-run guardrails clamped against AiSettings caps."""

    max_requests: int
    max_tokens: int
    timeout_seconds: float
    max_attachment_bytes: int
    max_attachments_per_turn: int


def load_guardrails(
    definition: AgentDefinition[Any] | None,
    *,
    max_requests: int | None = None,
    max_tokens: int | None = None,
    timeout_seconds: float | None = None,
) -> RuntimeGuardrails:
    """Resolve effective guardrails from AiSettings, clamped by overrides."""
    from sm_ai.core import services

    try:
        settings = services.current_settings()
    except Exception:
        settings = None

    cap_requests = int(getattr(settings, "agent_max_requests", 12))
    cap_tokens = int(getattr(settings, "agent_max_tokens", 32_000))
    cap_timeout = float(getattr(settings, "agent_request_timeout_seconds", 120))
    max_bytes = int(getattr(settings, "max_attachment_bytes", DEFAULT_MAX_ATTACHMENT_BYTES))
    max_count = int(
        getattr(settings, "max_attachments_per_turn", DEFAULT_MAX_ATTACHMENTS_PER_TURN)
    )

    eff_requests = cap_requests
    if definition is not None and definition.max_requests is not None:
        eff_requests = min(eff_requests, definition.max_requests)
    if max_requests is not None:
        eff_requests = min(eff_requests, max_requests)

    eff_tokens = cap_tokens
    if definition is not None and definition.max_tokens is not None:
        eff_tokens = min(eff_tokens, definition.max_tokens)
    if max_tokens is not None:
        eff_tokens = min(eff_tokens, max_tokens)

    eff_timeout = cap_timeout if timeout_seconds is None else min(cap_timeout, timeout_seconds)
    return RuntimeGuardrails(
        max_requests=max(1, eff_requests),
        max_tokens=max(1, eff_tokens),
        timeout_seconds=max(0.1, eff_timeout),
        max_attachment_bytes=max(1, max_bytes),
        max_attachments_per_turn=max(1, max_count),
    )


def build_usage_limits(guardrails: RuntimeGuardrails) -> UsageLimits:
    return UsageLimits(
        request_limit=guardrails.max_requests,
        total_tokens_limit=guardrails.max_tokens,
    )


def resolve_run_model(
    agent: Agent[Any, Any],
    *,
    tier: ModelTier,
    explicit_model: Model | None,
) -> Model | None:
    """Return the model to pass to ``agent.run`` / ``agent.run_stream_events``."""
    if explicit_model is not None:
        return explicit_model
    if agent.model is not None:
        return None
    from sm_ai.connections import resolve
    from sm_ai.core import services

    try:
        settings = services.current_settings()
        sig = inspect.signature(resolve.build_chat_model)
        if "tier" in sig.parameters:
            return resolve.build_chat_model(settings, tier=tier)
        return resolve.build_chat_model(settings)
    except AiError as exc:
        raise AgentRuntimeError("ai_not_configured", str(exc)) from exc


def with_deferred_output_type(agent: Agent[Any, Any]) -> Any:
    """Ensure ``DeferredToolRequests`` is accepted so ``ApprovalRequired`` pauses cleanly."""
    current = agent.output_type
    if current is DeferredToolRequests:
        return None
    if isinstance(current, (list, tuple)):
        if DeferredToolRequests in current:
            return None
        return [*current, DeferredToolRequests]
    return [current, DeferredToolRequests]


def verify_and_build_deferred_results(
    resume: ApprovalDecision,
    pending_record: Mapping[str, Any] | None,
) -> DeferredToolResults:
    """Strictly verify a client approval resume against server-owned pending state."""
    if not isinstance(pending_record, Mapping):
        raise AgentRuntimeError("approval_invalid", "No pending tool approval exists for this run.")
    expected_run_id = str(pending_record.get("run_id") or "")
    if not expected_run_id or resume.run_id != expected_run_id:
        raise AgentRuntimeError(
            "approval_invalid", "Approval run_id does not match the pending run."
        )

    expected_ids: set[str] = set()
    raw_approvals = pending_record.get("approvals")
    if isinstance(raw_approvals, Sequence) and not isinstance(raw_approvals, (str, bytes)):
        for item in raw_approvals:
            if isinstance(item, Mapping) and item.get("tool_call_id"):
                expected_ids.add(str(item["tool_call_id"]))
    elif isinstance(pending_record.get("tool_call_ids"), Sequence):
        for tc_id in pending_record["tool_call_ids"]:
            expected_ids.add(str(tc_id))

    if not expected_ids:
        raise AgentRuntimeError("approval_invalid", "Pending approval record has no tool calls.")

    if set(resume.decisions.keys()) != expected_ids:
        raise AgentRuntimeError(
            "approval_invalid",
            "Submitted approval tool_call_ids do not match pending approvals.",
        )

    approvals: dict[str, Any] = {}
    for tc_id, approved in resume.decisions.items():
        if approved:
            approvals[tc_id] = ToolApproved(override_args=resume.override_args.get(tc_id))
        else:
            reason = resume.denial_reasons.get(tc_id, "The tool call was denied.")
            approvals[tc_id] = ToolDenied(message=reason)
    return DeferredToolResults(approvals=approvals)


def extract_pending_approvals(
    deferred: DeferredToolRequests, *, run_id: str
) -> tuple[PendingApprovalItem, ...]:
    items: list[PendingApprovalItem] = []
    for tc in deferred.approvals:
        meta = dict(deferred.metadata.get(tc.tool_call_id, {}))
        items.append(
            PendingApprovalItem(
                interrupt_id=f"{run_id}:{tc.tool_call_id}",
                tool_call_id=tc.tool_call_id,
                tool_name=tc.tool_name,
                args=tc.args_as_dict(),
                metadata=meta,
            )
        )
    return tuple(items)


def serialize_pending_approval(
    run_id: str, items: Sequence[PendingApprovalItem]
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "approvals": [
            {
                "interrupt_id": item.interrupt_id,
                "tool_call_id": item.tool_call_id,
                "tool_name": item.tool_name,
                "args": item.args,
                "metadata": item.metadata,
            }
            for item in items
        ],
    }


def normalize_runtime_error(exc: Exception) -> AgentRuntimeError:
    """Map provider/framework exceptions to stable codes without leaking stack traces."""
    if isinstance(exc, AgentRuntimeError):
        return exc
    if isinstance(exc, RunCancelled):
        return AgentRuntimeError("cancelled", "Agent run was cancelled.")
    if isinstance(exc, UsageLimitExceeded):
        return AgentRuntimeError(
            "usage_limit_exceeded", "Agent run exceeded configured usage limits."
        )
    if isinstance(exc, TimeoutError):
        return AgentRuntimeError("ai_error", "Agent run timed out.")
    if isinstance(exc, AiError):
        return AgentRuntimeError("ai_not_configured", str(exc))
    if isinstance(exc, (ModelAPIError, UnexpectedModelBehavior)):
        return AgentRuntimeError("ai_error", "AI provider request failed.")
    return AgentRuntimeError("ai_error", "Agent execution failed.")
