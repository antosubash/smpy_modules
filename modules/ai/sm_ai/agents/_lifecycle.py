"""Run preparation and atomic claim setup for agent execution."""

from __future__ import annotations

import inspect
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic_ai import Agent, DeferredToolResults
from pydantic_ai.usage import UsageLimits

from sm_ai.agents._finalize import (
    finalize_store as finalize_store,
)
from sm_ai.agents._finalize import (
    iter_stream_with_custom_events as iter_stream_with_custom_events,
)
from sm_ai.agents._finalize import (
    stop_watcher as stop_watcher,
)
from sm_ai.agents._finalize import (
    unwind_claim as unwind_claim,
)
from sm_ai.agents._finalize import (
    watch_store_cancellation as watch_store_cancellation,
)
from sm_ai.agents._runtime_helpers import (
    build_usage_limits,
    load_guardrails,
    resolve_run_model,
    verify_and_build_deferred_results,
    with_deferred_output_type,
)
from sm_ai.agents.attachments import resolve_attachments
from sm_ai.agents.types import (
    AgentDefinition,
    AgentRuntimeError,
    AiRequestContext,
    ApprovalDecision,
    AttachmentInput,
    CustomEventEmitter,
    ModelTier,
    ThreadStoreProtocol,
)

if TYPE_CHECKING:
    from pydantic_ai.messages import ModelMessage
    from pydantic_ai.models import Model
    from pydantic_ai.toolsets import AbstractToolset


@dataclass(slots=True)
class PreparedRun:
    """Validated inputs and claimed state for one agent run."""

    agent: Agent[Any, Any]
    deps: Any
    user_prompt: Any
    model: Model | None
    output_type: Any
    usage_limits: UsageLimits
    deferred_results: DeferredToolResults | None
    history: list[ModelMessage] | None
    run_id: str
    timeout_seconds: float
    emitter: CustomEventEmitter
    claimed: bool
    prior_turn_requests: int = 0
    prior_turn_tokens: int = 0
    pending_approval: Mapping[str, Any] | None = None
    agent_id: str = ""
    agent_title: str = ""
    tier: ModelTier = "chat"
    notification_link: str | None = None
    notify_after_seconds: float | None = None


async def _build_deps[DepsT](
    definition: AgentDefinition[DepsT] | None, context: AiRequestContext
) -> Any:
    if definition is None:
        return None
    result = definition.deps_factory(context)
    if inspect.isawaitable(result):
        return await result
    return result


def _extract_pending_dict(record: Any) -> Mapping[str, Any] | None:
    if record is None:
        return None
    raw = getattr(record, "pending_approval_json", None) or getattr(
        record, "pending_approval", None
    )
    return raw if isinstance(raw, Mapping) else None


async def _claim_thread(
    store: ThreadStoreProtocol,
    thread_id: str,
    *,
    expect_status: str,
    expected_pending_run_id: str | None,
) -> Any:
    sig = inspect.signature(store.claim_run)
    kwargs: dict[str, Any] = {"expect_status": expect_status}
    if expected_pending_run_id is not None and "expected_pending_run_id" in sig.parameters:
        kwargs["expected_pending_run_id"] = expected_pending_run_id
    return await store.claim_run(thread_id, **kwargs)


async def prepare_execution[DepsT](
    definition_or_agent: AgentDefinition[DepsT] | Agent[DepsT, Any],
    prompt: str | None,
    *,
    context: AiRequestContext,
    store: ThreadStoreProtocol | None,
    thread_id: str | None,
    tier: ModelTier | None,
    model: Model | None,
    attachments: Sequence[AttachmentInput],
    resume: ApprovalDecision | None,
    custom_events: CustomEventEmitter | None,
    message_history: Sequence[ModelMessage] | None,
    pending_approvals: Mapping[str, Any] | None,
    max_requests: int | None,
    max_tokens: int | None,
    timeout_seconds: float | None,
    run_id: str | None,
    toolsets: Sequence[AbstractToolset[DepsT]] | None = None,
    notify_after_seconds: float | None = None,
    notify_link: str | None = None,
) -> PreparedRun:
    if isinstance(definition_or_agent, AgentDefinition):
        definition: AgentDefinition[DepsT] | None = definition_or_agent
        agent: Agent[DepsT, Any] = definition_or_agent.agent
    else:
        definition = None
        agent = definition_or_agent
    effective_tier: ModelTier = tier or (definition.tier if definition is not None else "chat")
    guardrails = load_guardrails(
        definition,
        max_requests=max_requests,
        max_tokens=max_tokens,
        timeout_seconds=timeout_seconds,
    )
    resolved_model = resolve_run_model(agent, tier=effective_tier, explicit_model=model)
    effective_run_id = run_id or uuid.uuid4().hex
    emitter = custom_events or context.custom_events or CustomEventEmitter()
    context.custom_events = emitter

    user_prompt: Any = None
    if resume is None:
        resolver = definition.attachment_resolver if definition is not None else None
        resolved_files = await resolve_attachments(
            attachments,
            context=context,
            resolver=resolver,
            max_bytes=guardrails.max_attachment_bytes,
            max_count=guardrails.max_attachments_per_turn,
        )
        user_prompt = [prompt or "", *resolved_files] if resolved_files else prompt

    claimed = False
    claimed_rec: Any = None
    saved_pending: Mapping[str, Any] | None = pending_approvals
    pre_claim_pending: Mapping[str, Any] | None = None
    if store is not None and thread_id is not None:
        expect_status = "awaiting_approval" if resume is not None else "idle"
        if resume is not None:
            pre_claim_pending = _extract_pending_dict(await store.get_thread(thread_id))
        try:
            claimed_rec = await _claim_thread(
                store,
                thread_id,
                expect_status=expect_status,
                expected_pending_run_id=resume.run_id if resume is not None else None,
            )
        except Exception as exc:
            if isinstance(exc, AgentRuntimeError):
                raise
            if resume is not None:
                raise AgentRuntimeError(
                    "approval_invalid", "Thread is not awaiting tool approval for this run."
                ) from exc
            raise AgentRuntimeError("thread_busy", "Thread already has an active run.") from exc
        claimed = True

    try:
        if store is not None and thread_id is not None and resume is not None:
            saved_pending = _extract_pending_dict(claimed_rec)
            if saved_pending is None:
                saved_pending = _extract_pending_dict(await store.get_thread(thread_id))
        deferred_results = None
        prior_requests = 0
        prior_tokens = 0
        if resume is not None:
            deferred_results = verify_and_build_deferred_results(resume, saved_pending)
            if isinstance(saved_pending, Mapping):
                prior_requests = int(saved_pending.get("turn_requests") or 0)
                prior_tokens = int(saved_pending.get("turn_tokens") or 0)
        usage_limits = build_usage_limits(
            guardrails, used_requests=prior_requests, used_tokens=prior_tokens
        )
        history: list[ModelMessage] | None = (
            await store.load_history(thread_id)
            if store is not None and thread_id is not None
            else (list(message_history) if message_history is not None else None)
        )
        deps = await _build_deps(definition, context)
    except BaseException:
        if claimed:
            await unwind_claim(
                store,
                thread_id,
                context=context,
                restore_pending=(
                    (saved_pending or pre_claim_pending) if resume is not None else None
                ),
            )
        raise

    resolved_link = notify_link
    if resolved_link is None and thread_id and definition is not None and definition.thread_url:
        try:
            resolved_link = definition.thread_url(thread_id)
        except Exception:
            resolved_link = None

    return PreparedRun(
        agent=agent,
        deps=deps,
        user_prompt=user_prompt,
        model=resolved_model,
        output_type=with_deferred_output_type(agent, toolsets=toolsets),
        usage_limits=usage_limits,
        deferred_results=deferred_results,
        history=history,
        run_id=effective_run_id,
        timeout_seconds=guardrails.timeout_seconds,
        emitter=emitter,
        claimed=claimed,
        prior_turn_requests=prior_requests,
        prior_turn_tokens=prior_tokens,
        pending_approval=saved_pending if resume is not None else None,
        agent_id=(
            definition.id if definition is not None else str(getattr(agent, "name", None) or "")
        ),
        agent_title=definition.title if definition is not None else "",
        tier=effective_tier,
        notification_link=resolved_link,
        notify_after_seconds=notify_after_seconds,
    )
