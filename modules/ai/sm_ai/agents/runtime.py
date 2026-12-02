"""Agent execution runtime: ``run_agent`` and ``stream_agent`` on Pydantic AI 2.x."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from pydantic_ai import Agent, CancellationToken

from sm_ai.agents._lifecycle import finalize_store, prepare_execution, watch_store_cancellation
from sm_ai.agents._runtime_helpers import normalize_runtime_error
from sm_ai.agents.types import (
    AgentDefinition,
    AiRequestContext,
    AiRunResult,
    ApprovalDecision,
    AttachmentInput,
    CustomEventEmitter,
    ModelTier,
    ThreadStoreProtocol,
)
from sm_ai.streaming.tanstack import TanStackEventEncoder
from sm_ai.streaming.translator import StreamEventTranslator

if TYPE_CHECKING:
    from pydantic_ai.messages import ModelMessage
    from pydantic_ai.models import Model
    from pydantic_ai.toolsets import AbstractToolset


async def run_agent[DepsT](
    definition_or_agent: AgentDefinition[DepsT] | Agent[DepsT, Any],
    prompt: str | None = None,
    *,
    context: AiRequestContext,
    store: ThreadStoreProtocol | None = None,
    thread_id: str | None = None,
    tier: ModelTier | None = None,
    model: Model | None = None,
    attachments: Sequence[AttachmentInput] = (),
    resume: ApprovalDecision | None = None,
    custom_events: CustomEventEmitter | None = None,
    cancellation_token: CancellationToken | None = None,
    message_history: Sequence[ModelMessage] | None = None,
    pending_approvals: Mapping[str, Any] | None = None,
    max_requests: int | None = None,
    max_tokens: int | None = None,
    timeout_seconds: float | None = None,
    cancel_poll_interval: float = 0.5,
    toolsets: Sequence[AbstractToolset[DepsT]] | None = None,
    run_id: str | None = None,
) -> AiRunResult:
    """Execute one agent turn (or resume a paused HITL approval) and return ``AiRunResult``."""
    prep = await prepare_execution(
        definition_or_agent,
        prompt,
        context=context,
        store=store,
        thread_id=thread_id,
        tier=tier,
        model=model,
        attachments=attachments,
        resume=resume,
        custom_events=custom_events,
        message_history=message_history,
        pending_approvals=pending_approvals,
        max_requests=max_requests,
        max_tokens=max_tokens,
        timeout_seconds=timeout_seconds,
        run_id=run_id,
    )
    token = cancellation_token or CancellationToken()
    watcher = (
        asyncio.create_task(
            watch_store_cancellation(store, thread_id, token, cancel_poll_interval)
        )
        if store is not None and thread_id is not None
        else None
    )
    try:
        async with asyncio.timeout(prep.timeout_seconds):
            run_result = await prep.agent.run(
                prep.user_prompt,
                deps=prep.deps,
                model=prep.model,
                output_type=prep.output_type,
                message_history=prep.history,
                deferred_tool_results=prep.deferred_results,
                usage_limits=prep.usage_limits,
                cancellation_token=token,
                toolsets=toolsets,
            )
        return await finalize_store(
            store, thread_id, run_id=prep.run_id, run_result=run_result
        )
    except Exception as exc:
        if prep.claimed and store is not None and thread_id is not None:
            await store.finish_run(thread_id)
        raise normalize_runtime_error(exc) from exc
    finally:
        if watcher is not None:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher


async def stream_agent[DepsT](
    definition_or_agent: AgentDefinition[DepsT] | Agent[DepsT, Any],
    prompt: str | None = None,
    *,
    context: AiRequestContext,
    store: ThreadStoreProtocol | None = None,
    thread_id: str | None = None,
    tier: ModelTier | None = None,
    model: Model | None = None,
    attachments: Sequence[AttachmentInput] = (),
    resume: ApprovalDecision | None = None,
    custom_events: CustomEventEmitter | None = None,
    cancellation_token: CancellationToken | None = None,
    message_history: Sequence[ModelMessage] | None = None,
    pending_approvals: Mapping[str, Any] | None = None,
    max_requests: int | None = None,
    max_tokens: int | None = None,
    timeout_seconds: float | None = None,
    cancel_poll_interval: float = 0.5,
    toolsets: Sequence[AbstractToolset[DepsT]] | None = None,
    run_id: str | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Stream one agent turn as TanStack AI / AG-UI chunk dicts."""
    prep = await prepare_execution(
        definition_or_agent,
        prompt,
        context=context,
        store=store,
        thread_id=thread_id,
        tier=tier,
        model=model,
        attachments=attachments,
        resume=resume,
        custom_events=custom_events,
        message_history=message_history,
        pending_approvals=pending_approvals,
        max_requests=max_requests,
        max_tokens=max_tokens,
        timeout_seconds=timeout_seconds,
        run_id=run_id,
    )
    eff_thread_id = thread_id or ""
    translator = StreamEventTranslator(run_id=prep.run_id)
    token = cancellation_token or CancellationToken()
    watcher = (
        asyncio.create_task(
            watch_store_cancellation(store, thread_id, token, cancel_poll_interval)
        )
        if store is not None and thread_id is not None
        else None
    )

    yield TanStackEventEncoder.run_started(thread_id=eff_thread_id, run_id=prep.run_id)
    try:
        async with asyncio.timeout(prep.timeout_seconds):
            async with prep.agent.run_stream_events(
                prep.user_prompt,
                deps=prep.deps,
                model=prep.model,
                output_type=prep.output_type,
                message_history=prep.history,
                deferred_tool_results=prep.deferred_results,
                usage_limits=prep.usage_limits,
                cancellation_token=token,
                toolsets=toolsets,
            ) as stream:
                async for event in stream:
                    for name, value in prep.emitter.drain_nowait():
                        yield TanStackEventEncoder.custom(name=name, value=value)
                    for chunk in translator.translate(event):
                        yield chunk
                for name, value in prep.emitter.drain_nowait():
                    yield TanStackEventEncoder.custom(name=name, value=value)
                final = await finalize_store(
                    store, thread_id, run_id=prep.run_id, run_result=stream.result
                )
        finish_reason = "tool_approval" if final.status == "awaiting_approval" else "stop"
        yield TanStackEventEncoder.run_finished(
            thread_id=eff_thread_id,
            run_id=prep.run_id,
            finish_reason=finish_reason,
            prompt_tokens=final.input_tokens,
            completion_tokens=final.output_tokens,
        )
    except Exception as exc:
        if prep.claimed and store is not None and thread_id is not None:
            await store.finish_run(thread_id)
        err = normalize_runtime_error(exc)
        yield TanStackEventEncoder.run_error(code=err.code, message=err.message)
    finally:
        if watcher is not None:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher
