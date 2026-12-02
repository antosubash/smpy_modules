"""Best-effort usage recording hooks for the agent runtime."""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any

from sm_ai.usage.logger import record_usage


def _agent_source(agent_id: str) -> str:
    return f"agent:{agent_id}" if agent_id else "agent"


def _model_name(prep: Any, fallback: str = "") -> str:
    if fallback:
        return fallback
    raw = prep.model if prep.model is not None else getattr(prep.agent, "model", None)
    if isinstance(raw, str):
        return raw
    return str(getattr(raw, "model_name", None) or "")


async def record_agent_usage(
    prep: Any,
    *,
    result: Any,
    context: Any,
    started: float,
) -> None:
    """Record a completed or awaiting-approval agent turn."""
    outcome = "awaiting_approval" if result.status == "awaiting_approval" else "ok"
    await record_usage(
        source=_agent_source(prep.agent_id),
        tier=prep.tier,
        model_name=_model_name(prep, result.model_name),
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        latency_ms=int((time.monotonic() - started) * 1000),
        outcome=outcome,
        tenant_id=context.tenant_id,
    )


async def record_agent_error(
    prep: Any,
    *,
    context: Any,
    err: Any,
    started: float,
    run_usage: Any = None,
) -> None:
    """Record a failed agent turn, preserving any tokens consumed before failure."""
    await record_usage(
        source=_agent_source(prep.agent_id),
        tier=prep.tier,
        model_name=_model_name(prep),
        input_tokens=int(getattr(run_usage, "input_tokens", 0) or 0),
        output_tokens=int(getattr(run_usage, "output_tokens", 0) or 0),
        latency_ms=int((time.monotonic() - started) * 1000),
        outcome=err.code,
        tenant_id=context.tenant_id,
    )


async def record_agent_cancelled(
    prep: Any,
    *,
    context: Any,
    started: float,
    run_usage: Any = None,
) -> None:
    """Record a cancelled run or disconnected stream without masking cancellation."""
    with contextlib.suppress(BaseException):
        await asyncio.wait_for(
            asyncio.shield(
                record_usage(
                    source=_agent_source(prep.agent_id),
                    tier=prep.tier,
                    model_name=_model_name(prep),
                    input_tokens=int(getattr(run_usage, "input_tokens", 0) or 0),
                    output_tokens=int(getattr(run_usage, "output_tokens", 0) or 0),
                    latency_ms=int((time.monotonic() - started) * 1000),
                    outcome="cancelled",
                    tenant_id=context.tenant_id,
                )
            ),
            timeout=2.0,
        )
