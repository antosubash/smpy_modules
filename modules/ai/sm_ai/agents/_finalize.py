"""Thread-store finalization, session cleanup, claim unwind, and cancellation polling."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Mapping
from typing import Any

from pydantic_ai import CancellationToken, DeferredToolRequests

from sm_ai.agents._runtime_helpers import extract_pending_approvals, serialize_pending_approval
from sm_ai.agents.types import AiRequestContext, AiRunResult, ThreadStoreProtocol


async def finalize_context_session(session: Any) -> None:
    """Commit any open transaction on ``context.session`` before independent store writes."""
    if session is None:
        return
    in_tx = getattr(session, "in_transaction", None)
    commit = getattr(session, "commit", None)
    if callable(commit) and (not callable(in_tx) or in_tx()):
        await commit()


async def rollback_context_session(session: Any) -> None:
    """Roll back ``context.session`` so SQLite writer locks never block error cleanup."""
    if session is None:
        return
    in_tx = getattr(session, "in_transaction", None)
    rollback = getattr(session, "rollback", None)
    if callable(rollback) and (not callable(in_tx) or in_tx()):
        with contextlib.suppress(Exception):
            await rollback()


async def unwind_claim(
    store: ThreadStoreProtocol | None,
    thread_id: str | None,
    *,
    context: AiRequestContext,
    restore_pending: Mapping[str, Any] | None = None,
) -> None:
    """Roll back ``context.session`` and release or restore a claimed thread."""
    await rollback_context_session(context.session)
    if store is None or thread_id is None:
        return
    if restore_pending is not None:
        await store.pause_for_approval(thread_id, pending_approval=dict(restore_pending))
    else:
        await store.finish_run(thread_id)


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


async def finalize_store(
    store: ThreadStoreProtocol | None,
    thread_id: str | None,
    *,
    context: AiRequestContext,
    run_id: str,
    run_result: Any,
    prior_turn_requests: int = 0,
    prior_turn_tokens: int = 0,
) -> AiRunResult:
    await finalize_context_session(context.session)
    raw_usage = getattr(run_result, "usage", None)
    usage = raw_usage() if callable(raw_usage) else raw_usage
    in_tok = int(getattr(usage, "input_tokens", 0) or 0)
    out_tok = int(getattr(usage, "output_tokens", 0) or 0)
    reqs = int(getattr(usage, "requests", 0) or 0)
    new_msgs = list(run_result.new_messages())
    all_msgs = list(run_result.all_messages())
    response = getattr(run_result, "response", None)
    model_name = str(
        getattr(response, "model_name", None) or getattr(run_result, "model_name", None) or ""
    )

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
                pending_approval=serialize_pending_approval(
                    run_id,
                    pending,
                    turn_requests=prior_turn_requests + reqs,
                    turn_tokens=prior_turn_tokens + in_tok + out_tok,
                ),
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
