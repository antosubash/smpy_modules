"""Agent execution runtime: ``run_agent`` and ``stream_agent`` on Pydantic AI 2.x."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from pydantic_ai import Agent, CancellationToken

from sm_ai.agents._lifecycle import (
    finalize_store,
    prepare_execution,
    unwind_claim,
    watch_store_cancellation,
)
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


async def _iter_stream_with_custom_events(
    stream: AsyncIterator[Any],
    emitter: CustomEventEmitter,
) -> AsyncIterator[tuple[str, Any]]:
    """Yield ``("custom", (name, value))`` and ``("event", event)`` concurrently."""
    stream_iter = stream.__aiter__()

    async def _next_event() -> Any:
        return await stream_iter.__anext__()

    next_event: asyncio.Task[Any] | None = None
    next_custom: asyncio.Task[tuple[str, Any]] | None = None
    try:
        while True:
            if next_event is None:
                next_event = asyncio.create_task(_next_event())
            if next_custom is None:
                next_custom = asyncio.create_task(emitter.get())
            done, _ = await asyncio.wait(
                {next_event, next_custom},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if next_custom in done:
                item = next_custom.result()
                next_custom = None
                yield ("custom", item)
                for extra in emitter.drain_nowait():
                    yield ("custom", extra)
            if next_event in done:
                try:
                    event = next_event.result()
                except StopAsyncIteration:
                    next_event = None
                    break
                next_event = None
                yield ("event", event)
        for extra in emitter.drain_nowait():
            yield ("custom", extra)
    finally:
        for task in (next_event, next_custom):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
                    await task
        aclose: Any = getattr(stream_iter, "aclose", None)
        if aclose is not None:
            await aclose()


async def _stop_watcher(watcher: asyncio.Task[None] | None) -> None:
    if watcher is not None:
        watcher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watcher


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
        toolsets=toolsets,
    )
    token = cancellation_token or CancellationToken()
    watcher: asyncio.Task[None] | None = None
    finalized = False
    restore_pending = prep.pending_approval if resume is not None else None
    try:
        if store is not None and thread_id is not None:
            watcher = asyncio.create_task(
                watch_store_cancellation(store, thread_id, token, cancel_poll_interval)
            )
        async with asyncio.timeout(prep.timeout_seconds):
            restore_pending = None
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
        result = await finalize_store(
            store,
            thread_id,
            context=context,
            run_id=prep.run_id,
            run_result=run_result,
            prior_turn_requests=prep.prior_turn_requests,
            prior_turn_tokens=prep.prior_turn_tokens,
        )
        finalized = True
        return result
    except Exception as exc:
        if prep.claimed and not finalized:
            finalized = True
            await unwind_claim(store, thread_id, context=context, restore_pending=restore_pending)
        raise normalize_runtime_error(exc) from exc
    finally:
        await _stop_watcher(watcher)
        if prep.claimed and not finalized:
            await unwind_claim(store, thread_id, context=context, restore_pending=restore_pending)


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
        toolsets=toolsets,
    )
    eff_thread_id = thread_id or ""
    translator = StreamEventTranslator(run_id=prep.run_id)
    token = cancellation_token or CancellationToken()
    watcher: asyncio.Task[None] | None = None
    finalized = False
    restore_pending = prep.pending_approval if resume is not None else None

    try:
        if store is not None and thread_id is not None:
            watcher = asyncio.create_task(
                watch_store_cancellation(store, thread_id, token, cancel_poll_interval)
            )
        yield TanStackEventEncoder.run_started(thread_id=eff_thread_id, run_id=prep.run_id)
        async with asyncio.timeout(prep.timeout_seconds):
            restore_pending = None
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
                async for kind, payload in _iter_stream_with_custom_events(stream, prep.emitter):
                    if kind == "custom":
                        name, value = payload
                        yield TanStackEventEncoder.custom(name=name, value=value)
                    else:
                        for chunk in translator.translate(payload):
                            yield chunk
                final = await finalize_store(
                    store,
                    thread_id,
                    context=context,
                    run_id=prep.run_id,
                    run_result=stream.result,
                    prior_turn_requests=prep.prior_turn_requests,
                    prior_turn_tokens=prep.prior_turn_tokens,
                )
                finalized = True
        finish_reason = "tool_approval" if final.status == "awaiting_approval" else "stop"
        yield TanStackEventEncoder.run_finished(
            thread_id=eff_thread_id,
            run_id=prep.run_id,
            finish_reason=finish_reason,
            prompt_tokens=final.input_tokens,
            completion_tokens=final.output_tokens,
        )
    except Exception as exc:
        if prep.claimed and not finalized:
            finalized = True
            await unwind_claim(store, thread_id, context=context, restore_pending=restore_pending)
        err = normalize_runtime_error(exc)
        yield TanStackEventEncoder.run_error(code=err.code, message=err.message)
    finally:
        await _stop_watcher(watcher)
        if prep.claimed and not finalized:
            await unwind_claim(store, thread_id, context=context, restore_pending=restore_pending)
