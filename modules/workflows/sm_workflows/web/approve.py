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
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.api.resume import actor_allowed
from sm_workflows.core import constants
from sm_workflows.core.status import ACTIVE, RunStatus, StepKind, StepStatus
from sm_workflows.engine import tokens
from sm_workflows.models import WorkflowRun, WorkflowStep
from sm_workflows.web import serializers
from sm_workflows.web.names import user_labels
from sm_workflows.web.queries import Actor

__all__ = ["approve_props", "is_not_ready"]


def _waiting_step(run_id_col: Any, name: str) -> Any:
    return exists().where(
        col(WorkflowStep.run_id) == run_id_col,
        col(WorkflowStep.name) == name,
        col(WorkflowStep.kind) == StepKind.WAIT.value,
        col(WorkflowStep.status) == StepStatus.WAITING.value,
    )


async def _load_run_and_ready(
    db: AsyncSession, tenant: str, run_id: str, wait_name: str
) -> tuple[WorkflowRun | None, bool]:
    """Read the run and whether it is parked on ``wait_name`` in one SQL snapshot."""
    is_parked = (col(WorkflowRun.status) == RunStatus.WAITING.value) & _waiting_step(
        col(WorkflowRun.id), wait_name
    )
    stmt = select(WorkflowRun, is_parked).where(
        col(WorkflowRun.tenant_id) == tenant,
        col(WorkflowRun.id) == run_id,
    )
    found = (await db.execute(stmt)).first()
    if found is None:
        return None, False
    return found[0], bool(found[1])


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
    run, ready = await _load_run_and_ready(db, tenant, row.run_id, row.name)
    if run is None or run.status not in ACTIVE:
        return False
    return not ready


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
    run, ready = await _load_run_and_ready(db, tenant, row.run_id, row.name)
    if run is None or run.status not in ACTIVE:
        return {"valid": False}
    if not ready:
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
