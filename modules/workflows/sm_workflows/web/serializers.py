"""Rows as the admin pages and the JSON API see them.

A wait row carries the token's metadata only: never its hash or nonce, so
nothing the console shows (or a viewer copies) can be turned into a token.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sm_workflows.core.constants import NO_DEADLINE
from sm_workflows.models import WorkflowRun, WorkflowStep, WorkflowToken

__all__ = ["deadline", "effective_deadline", "iso", "run_detail", "run_row", "step_row", "wait_row"]


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def deadline(value: datetime) -> str | None:
    """A wait with no timeout never expires; say so (``None``) instead of "9999-01-01"."""
    return None if value >= NO_DEADLINE else value.isoformat()


def effective_deadline(expires_at: datetime, wake_at: datetime | None) -> str | None:
    """The earlier of a token's expiry and its wait's deadline (``run.wake_at``)."""
    limit = min(expires_at, wake_at) if wake_at is not None else expires_at
    return deadline(limit)


def run_row(
    run: WorkflowRun, *, stuck: bool, names: Mapping[str, str] | None = None
) -> dict[str, Any]:
    return {
        "id": run.id,
        "name": run.name,
        "version": run.version,
        "status": run.status,
        "stuck": stuck,
        "attempts": run.attempts,
        "start_key": run.start_key,
        "initiator_user_id": run.initiator_user_id,
        "initiator_name": (names or {}).get(run.initiator_user_id or ""),
        "created_at": iso(run.created_at),
        "updated_at": iso(run.updated_at),
        "finished_at": iso(run.finished_at),
        "wake_at": iso(run.wake_at),
    }


def run_detail(
    run: WorkflowRun, *, stuck: bool, registered: bool, names: Mapping[str, str] | None = None
) -> dict[str, Any]:
    return {
        **run_row(run, stuck=stuck, names=names),
        "input": run.input,
        "output": run.output,
        "error": run.error,
        "correlation_id": run.correlation_id,
        "heartbeat_at": iso(run.heartbeat_at),
        "definition_registered": registered,
    }


def step_row(step: WorkflowStep) -> dict[str, Any]:
    duration = (
        round((step.finished_at - step.started_at).total_seconds() * 1000)
        if step.finished_at is not None
        else None
    )
    return {
        "seq": step.seq,
        "name": step.name,
        "kind": step.kind,
        "status": step.status,
        "attempts": step.attempts,
        "started_at": iso(step.started_at),
        "finished_at": iso(step.finished_at),
        "duration_ms": duration,
        "output": step.output,
        "error": step.error,
    }


def wait_row(
    token: WorkflowToken, *, now: datetime, names: Mapping[str, str] | None = None
) -> dict[str, Any]:
    return {
        "name": token.name,
        "user_id": token.user_id,
        "user_name": (names or {}).get(token.user_id or ""),
        "role": token.role,
        "expires_at": deadline(token.expires_at),
        "consumed_at": iso(token.consumed_at),
        "created_at": iso(token.created_at),
        "expired": token.consumed_at is None and token.expires_at <= now,
    }
