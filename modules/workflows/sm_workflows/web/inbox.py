"""The ``Workflows/Inbox`` props: the open waits this user may answer.

SQL narrows to the tokens whose binding matches (the same rule as
``actor_allowed``, plus the ``workflows.resume`` gate on unbound waits);
``actor_allowed`` then gives the final answer on each row, so the rule lives in
one place.

An unbound token the run has not reached yet (a start-time claim before its
``run.token`` or wait) is left out and refused: answering it would spend it
before the run binds it, and the run would then fail.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from fastapi import Request
from simple_module_core.access.resources import ResourcePrincipal
from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import and_, exists, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.api.resume import actor_allowed
from sm_workflows.core import constants
from sm_workflows.core.status import RunStatus, StepKind, StepStatus
from sm_workflows.engine.waits import TOKEN_STEP_PREFIX
from sm_workflows.models import WorkflowRun, WorkflowStep, WorkflowToken
from sm_workflows.web import serializers
from sm_workflows.web.names import user_labels
from sm_workflows.web.queries import Actor

__all__ = ["inbox_props", "is_answerable"]


def _addressed_to(actor: Actor, may_resume: bool) -> Any:
    user, role = col(WorkflowToken.user_id), col(WorkflowToken.role)
    mine = and_(
        or_(user.is_(None), user == actor.id),
        or_(role.is_(None), role.in_(sorted(actor.roles))),
    )
    # A wait bound to nobody is open to anyone holding the raw token: the inbox
    # lists it only for those who may resume waits at all.
    return and_(mine, or_(user.is_not(None), role.is_not(None), may_resume))


def _parked() -> Any:
    """The run is currently parked on this token's wait step."""
    return exists().where(
        col(WorkflowStep.run_id) == col(WorkflowToken.run_id),
        col(WorkflowStep.name) == col(WorkflowToken.name),
        col(WorkflowStep.kind) == StepKind.WAIT.value,
        col(WorkflowStep.status) == StepStatus.WAITING.value,
    )


def _reached() -> Any:
    """The token is bound, or its run has reached it (``run.token`` ran, or it is parked on it)."""
    token_ran = exists().where(
        col(WorkflowStep.run_id) == col(WorkflowToken.run_id),
        col(WorkflowStep.name) == literal(TOKEN_STEP_PREFIX).concat(col(WorkflowToken.name)),
        col(WorkflowStep.kind) == StepKind.TOKEN.value,
        col(WorkflowStep.status) == StepStatus.COMPLETED.value,
    )
    bound = or_(col(WorkflowToken.user_id).is_not(None), col(WorkflowToken.role).is_not(None))
    return or_(bound, token_ran, _parked())


_JOINED = col(WorkflowRun.id) == col(WorkflowToken.run_id)


def _open(tenant: str) -> tuple[Any, ...]:
    return (
        col(WorkflowToken.tenant_id) == tenant,
        col(WorkflowRun.tenant_id) == tenant,
        col(WorkflowToken.consumed_at).is_(None),
        col(WorkflowToken.expires_at) > utcnow(),
        col(WorkflowRun.status) == RunStatus.WAITING.value,
        _reached(),
    )


async def is_answerable(db: AsyncSession, tenant: str, run_id: str, name: str) -> bool:
    """Would the inbox list run ``run_id``'s wait ``name`` (binding aside)?"""
    stmt = (
        select(col(WorkflowToken.id))
        .join(WorkflowRun, _JOINED)
        .where(*_open(tenant), col(WorkflowToken.run_id) == run_id, col(WorkflowToken.name) == name)
    )
    return (await db.execute(stmt.limit(1))).first() is not None


async def inbox_props(
    db: AsyncSession,
    tenant: str,
    principal: ResourcePrincipal,
    page: int,
    request: Request | None = None,
) -> dict[str, Any]:
    actor = Actor.of(principal)
    where = (*_open(tenant), _addressed_to(actor, principal.has(constants.PERM_RESUME)))
    count = select(func.count()).select_from(WorkflowToken).join(WorkflowRun, _JOINED).where(*where)
    total = int((await db.execute(count)).scalar_one())
    pages = max(1, math.ceil(total / constants.PAGE_SIZE))
    page = min(max(page, 1), pages)
    stmt = (
        select(WorkflowToken, WorkflowRun, _parked())
        .join(WorkflowRun, _JOINED)
        .where(*where)
        .order_by(col(WorkflowToken.created_at).desc(), col(WorkflowToken.id).desc())
        .offset((page - 1) * constants.PAGE_SIZE)
        .limit(constants.PAGE_SIZE)
    )
    rows = [
        (token, run, bool(is_parked))
        for token, run, is_parked in (await db.execute(stmt)).all()
        if actor_allowed(token.user_id, token.role, actor)
    ]
    names = await user_labels(request, db, (run.initiator_user_id for _, run, _ in rows))
    return {
        "items": [_item(token, run, names, is_parked=is_parked) for token, run, is_parked in rows],
        "page": page,
        "pages": pages,
        "total": total,
        "can": {"view": principal.has(constants.PERM_VIEW)},
    }


def _item(
    token: WorkflowToken,
    run: WorkflowRun,
    names: Mapping[str, str],
    *,
    is_parked: bool,
) -> dict[str, Any]:
    wake_at = run.wake_at if is_parked else None
    return {
        "run_id": run.id,
        "workflow": run.name,
        "version": run.version,
        "wait": token.name,
        "initiator_user_id": run.initiator_user_id,
        "initiator_name": names.get(run.initiator_user_id or ""),
        "created_at": serializers.iso(run.created_at),
        "expires_at": serializers.effective_deadline(token.expires_at, wake_at),
        "binding": {"user": token.user_id is not None, "role": token.role},
    }
