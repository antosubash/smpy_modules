"""The ``Workflows/Approve`` props: what an emailed approval link shows.

The token is looked up by hash and never consumed here. Every state in which
the link cannot be answered (unknown, expired, consumed, another tenant's, the
wrong actor, a finished run) is the same ``{"valid": False}``, so the page is
no oracle for which tokens exist.

An open token is answerable only once its run is parked on that token's wait;
before that (still sleeping, pending or running) the page says ``ready: False``
and ``POST /approve`` leaves the token unconsumed, so an early answer can never
make the engine refuse the later ``run.token`` call.
"""

from __future__ import annotations

from typing import Any

from fastapi import Request
from simple_module_core.access.resources import ResourcePrincipal
from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.api.resume import actor_allowed
from sm_workflows.core import constants
from sm_workflows.core.status import ACTIVE, RunStatus, StepKind, StepStatus
from sm_workflows.engine import tokens
from sm_workflows.models import WorkflowStep
from sm_workflows.web import serializers
from sm_workflows.web.names import user_labels
from sm_workflows.web.queries import Actor, load_run

__all__ = ["approve_props", "is_not_ready"]


async def _is_open_wait(db: AsyncSession, run_id: str, status: str, name: str) -> bool:
    """Is the run parked (``waiting``) on the wait step ``name``?"""
    if status != RunStatus.WAITING:
        return False
    stmt = select(col(WorkflowStep.id)).where(
        col(WorkflowStep.run_id) == run_id,
        col(WorkflowStep.name) == name,
        col(WorkflowStep.kind) == StepKind.WAIT.value,
        col(WorkflowStep.status) == StepStatus.WAITING.value,
    )
    return (await db.execute(stmt.limit(1))).first() is not None


async def is_not_ready(db: AsyncSession, tenant: str, raw: str, actor: Any) -> bool:
    """True when ``actor`` holds an open token whose run is not yet waiting on it.

    Every other case (unknown, spent, not this actor's, a finished run) is
    ``False``, left to ``resume`` to refuse as ``not_found``.
    """
    if not raw or len(raw) > constants.MAX_TOKEN_LEN:
        return False
    row = await tokens.get_token_by_hash(db, tokens.hash_token(raw), tenant)
    if row is None or row.consumed_at is not None or row.expires_at <= utcnow():
        return False
    if not actor_allowed(row.user_id, row.role, actor):
        return False
    run = await load_run(db, tenant, row.run_id)
    if run is None or run.status not in ACTIVE:
        return False
    return not await _is_open_wait(db, run.id, run.status, row.name)


async def approve_props(
    db: AsyncSession,
    tenant: str,
    raw: str | None,
    principal: ResourcePrincipal,
    request: Request | None = None,
) -> dict[str, Any]:
    if not raw or len(raw) > constants.MAX_TOKEN_LEN:
        return {"valid": False}
    row = await tokens.get_token_by_hash(db, tokens.hash_token(raw), tenant)
    if row is None or row.consumed_at is not None or row.expires_at <= utcnow():
        return {"valid": False}
    if not actor_allowed(row.user_id, row.role, Actor.of(principal)):
        return {"valid": False}
    run = await load_run(db, tenant, row.run_id)
    if run is None or run.status not in ACTIVE:
        return {"valid": False}
    if not await _is_open_wait(db, run.id, run.status, row.name):
        return {"valid": True, "ready": False}
    names = await user_labels(request, db, [run.initiator_user_id])
    return {
        "valid": True,
        "ready": True,
        "token": raw,
        "wait": {
            "name": row.name,
            "expires_at": serializers.effective_deadline(row.expires_at, run.wake_at),
            "binding": {"user": row.user_id is not None, "role": row.role},
        },
        "run": {
            "id": run.id,
            "name": run.name,
            "version": run.version,
            "created_at": serializers.iso(run.created_at),
            "initiator_user_id": run.initiator_user_id,
            "initiator_name": names.get(run.initiator_user_id or ""),
            "input": run.input,
        },
        "can": {"view": principal.has(constants.PERM_VIEW)},
    }
