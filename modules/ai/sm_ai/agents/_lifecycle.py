"""Run preparation, thread-store finalization, and DB cancellation polling."""

from __future__ import annotations

import asyncio
import inspect
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic_ai import Agent, CancellationToken, DeferredToolRequests, DeferredToolResults
from pydantic_ai.usage import UsageLimits

from sm_ai.agents._runtime_helpers import (
    build_usage_limits,
    extract_pending_approvals,
    load_guardrails,
    resolve_run_model,
    serialize_pending_approval,
    verify_and_build_deferred_results,
    with_deferred_output_type,
)
from sm_ai.agents.attachments import resolve_attachments
from sm_ai.agents.types import (
    AgentDefinition,
    AgentRuntimeError,
    AiRequestContext,
    AiRunResult,
    ApprovalDecision,
    AttachmentInput,
    CustomEventEmitter,
    ModelTier,
    ThreadStoreProtocol,
)

if TYPE_CHECKING:
    from pydantic_ai.messages import ModelMessage
    from pydantic_ai.models import Model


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


async def _build_deps[DepsT](
    definition: AgentDefinition[DepsT] | None, context: AiRequestContext
) -> Any:
    if definition is None:
        return None
    result = definition.deps_factory(context)
    if inspect.isawaitable(result):
        return await result
    return result


async def watch_store_cancellation(
    store: ThreadStoreProtocol,
    thread_id: str,
    token: CancellationToken,
    interval: float,
) -> None:
    try:
        while not token.cancelled:
            if await store.is_cancel_requested(thread_id):
                token.cancel()
                return
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        return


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

    deferred_results = None
    history: list[ModelMessage] | None = (
        list(message_history) if message_history is not None else None
    )
    user_prompt: Any = None
    claimed = False

    if resume is not None:
        server_pending = pending_approvals
        if store is not None and thread_id is not None:
            thread = await store.get_thread(thread_id)
            if thread is None or getattr(thread, "status", None) != "awaiting_approval":
                raise AgentRuntimeError(
                    "approval_invalid", "Thread is not awaiting tool approval."
                )
            server_pending = getattr(thread, "pending_approval_json", None) or getattr(
                thread, "pending_approval", None
            )
        deferred_results = verify_and_build_deferred_results(resume, server_pending)
    else:
        resolver = definition.attachment_resolver if definition is not None else None
        resolved_files = await resolve_attachments(
            attachments,
            context=context,
            resolver=resolver,
            max_bytes=guardrails.max_attachment_bytes,
            max_count=guardrails.max_attachments_per_turn,
        )
        user_prompt = [prompt or "", *resolved_files] if resolved_files else prompt

    if store is not None and thread_id is not None:
        expect_status = "awaiting_approval" if resume is not None else "idle"
        try:
            await store.claim_run(thread_id, expect_status=expect_status)
        except Exception as exc:
            if isinstance(exc, AgentRuntimeError):
                raise
            raise AgentRuntimeError("thread_busy", "Thread already has an active run.") from exc
        claimed = True
        history = await store.load_history(thread_id)

    deps = await _build_deps(definition, context)
    return PreparedRun(
        agent=agent,
        deps=deps,
        user_prompt=user_prompt,
        model=resolved_model,
        output_type=with_deferred_output_type(agent),
        usage_limits=build_usage_limits(guardrails),
        deferred_results=deferred_results,
        history=history,
        run_id=effective_run_id,
        timeout_seconds=guardrails.timeout_seconds,
        emitter=emitter,
        claimed=claimed,
    )


async def finalize_store(
    store: ThreadStoreProtocol | None,
    thread_id: str | None,
    *,
    run_id: str,
    run_result: Any,
) -> AiRunResult:
    usage = run_result.usage
    in_tok = int(getattr(usage, "input_tokens", 0) or 0)
    out_tok = int(getattr(usage, "output_tokens", 0) or 0)
    reqs = int(getattr(usage, "requests", 0) or 0)
    new_msgs = list(run_result.new_messages())
    all_msgs = list(run_result.all_messages())
    model_name = str(getattr(run_result, "model_name", "") or "")

    if store is not None and thread_id is not None and new_msgs:
        await store.append_messages(
            thread_id,
            run_id=run_id,
            messages=new_msgs,
            input_tokens=in_tok,
            output_tokens=out_tok,
            model_name=model_name,
        )

    if isinstance(run_result.output, DeferredToolRequests):
        pending = extract_pending_approvals(run_result.output, run_id=run_id)
        if store is not None and thread_id is not None:
            await store.pause_for_approval(
                thread_id,
                pending_approval=serialize_pending_approval(run_id, pending),
                input_tokens=in_tok,
                output_tokens=out_tok,
                requests=reqs,
            )
        return AiRunResult(
            run_id=run_id,
            output=run_result.output,
            status="awaiting_approval",
            input_tokens=in_tok,
            output_tokens=out_tok,
            requests=reqs,
            model_name=model_name,
            pending_approvals=pending,
            new_messages=new_msgs,
            all_messages=all_msgs,
        )

    if store is not None and thread_id is not None:
        await store.finish_run(
            thread_id, input_tokens=in_tok, output_tokens=out_tok, requests=reqs
        )
    return AiRunResult(
        run_id=run_id,
        output=run_result.output,
        status="completed",
        input_tokens=in_tok,
        output_tokens=out_tok,
        requests=reqs,
        model_name=model_name,
        new_messages=new_msgs,
        all_messages=all_msgs,
    )
