"""The admin console's reads, and the page props built from them.

Every statement names the tenant itself as well as running under the bound
one, so another tenant's run is simply absent (a 404 at the route).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast

from simple_module_core.access.resources import ResourcePrincipal
from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.api.resume import actor_allowed
from sm_workflows.contracts import get_definition, list_definitions
from sm_workflows.core import constants
from sm_workflows.core.status import ACTIVE, RunStatus
from sm_workflows.engine.tokens import TokenRow
from sm_workflows.models import WorkflowRun, WorkflowStep, WorkflowToken
from sm_workflows.web import serializers

__all__ = ["Actor", "clean_status", "load_run", "run_props", "runs_props"]

_STATUSES = frozenset(s.value for s in RunStatus)


@dataclass(frozen=True)
class Actor:
    """Who resumes a wait, in the shape ``api.resume.actor_allowed`` reads: the
    user id and the role names the framework resolved for this request (on a
    multi-tenant host, the membership role in the active tenant too)."""

    id: str | None
    roles: frozenset[str]

    @classmethod
    def of(cls, principal: ResourcePrincipal) -> Actor:
        return cls(id=principal.user_id, roles=frozenset(principal.roles))


def _stuck_cutoff() -> datetime:
    return utcnow() - timedelta(minutes=constants.STUCK_AFTER_MINUTES)


def _stuck(cutoff: datetime) -> Any:
    last_beat = func.coalesce(col(WorkflowRun.heartbeat_at), col(WorkflowRun.updated_at))
    return and_(col(WorkflowRun.status) == RunStatus.RUNNING.value, last_beat < cutoff)


def _is_stuck(run: WorkflowRun, cutoff: datetime) -> bool:
    last_beat = run.heartbeat_at or run.updated_at
    return run.status == RunStatus.RUNNING and last_beat < cutoff


def clean_status(status: str | None) -> str | None:
    """A known run status or ``stuck``; anything else is no filter."""
    return status if status in _STATUSES or status == constants.STUCK_FILTER else None


async def _counts(db: AsyncSession, tenant: str, cutoff: datetime) -> dict[str, int]:
    in_tenant = col(WorkflowRun.tenant_id) == tenant
    stmt = (
        select(col(WorkflowRun.status), func.count())
        .where(in_tenant)
        .group_by(col(WorkflowRun.status))
    )
    counts = dict.fromkeys(sorted(_STATUSES), 0)
    for status, n in (await db.execute(stmt)).all():
        counts[status] = int(n)
    stuck = select(func.count()).select_from(WorkflowRun).where(in_tenant, _stuck(cutoff))
    counts[constants.STUCK_FILTER] = int((await db.execute(stuck)).scalar_one())
    return counts


async def runs_props(
    db: AsyncSession,
    tenant: str,
    principal: ResourcePrincipal,
    *,
    status: str | None,
    name: str | None,
    page: int,
) -> dict[str, Any]:
    """The ``Workflows/Runs`` props: one page of runs, newest first."""
    cutoff = _stuck_cutoff()
    status = clean_status(status)
    where: list[Any] = [col(WorkflowRun.tenant_id) == tenant]
    if status == constants.STUCK_FILTER:
        where.append(_stuck(cutoff))
    elif status is not None:
        where.append(col(WorkflowRun.status) == status)
    if name:
        where.append(col(WorkflowRun.name) == name)
    count = select(func.count()).select_from(WorkflowRun).where(*where)
    total = int((await db.execute(count)).scalar_one())
    pages = max(1, math.ceil(total / constants.PAGE_SIZE))
    page = min(max(page, 1), pages)
    stmt = (
        select(WorkflowRun)
        .where(*where)
        .order_by(col(WorkflowRun.created_at).desc(), col(WorkflowRun.id).desc())
        .offset((page - 1) * constants.PAGE_SIZE)
        .limit(constants.PAGE_SIZE)
    )
    runs = (await db.execute(stmt)).scalars().all()
    manage = principal.has(constants.PERM_MANAGE)
    return {
        "runs": [serializers.run_row(r, stuck=_is_stuck(r, cutoff)) for r in runs],
        "counts": await _counts(db, tenant, cutoff),
        "filters": {"status": status, "name": name or None},
        "definitions": [d.name for d in list_definitions()],
        "page": page,
        "pages": pages,
        "total": total,
        "can": {
            "manage": manage,
            "startDemo": manage and get_definition(constants.DEMO_WORKFLOW) is not None,
        },
    }


async def load_run(db: AsyncSession, tenant: str, run_id: str) -> WorkflowRun | None:
    stmt = select(WorkflowRun).where(
        col(WorkflowRun.tenant_id) == tenant, col(WorkflowRun.id) == run_id
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def run_props(
    db: AsyncSession, tenant: str, run_id: str, principal: ResourcePrincipal
) -> dict[str, Any] | None:
    """The ``Workflows/Run`` props, or ``None`` when the tenant has no such run."""
    run = await load_run(db, tenant, run_id)
    if run is None:
        return None
    of_run = (col(WorkflowStep.tenant_id) == tenant, col(WorkflowStep.run_id) == run_id)
    steps = (
        (await db.execute(select(WorkflowStep).where(*of_run).order_by(col(WorkflowStep.seq))))
        .scalars()
        .all()
    )
    tokens = (
        (
            await db.execute(
                select(WorkflowToken)
                .where(col(WorkflowToken.tenant_id) == tenant, col(WorkflowToken.run_id) == run_id)
                .order_by(col(WorkflowToken.created_at), col(WorkflowToken.id))
            )
        )
        .scalars()
        .all()
    )
    now = utcnow()
    actor = Actor.of(principal)
    may_resume = principal.has(constants.PERM_RESUME) and run.status in ACTIVE

    def resumable(token: WorkflowToken) -> bool:
        open_ = token.consumed_at is None and token.expires_at > now
        # ``actor_allowed`` reads only the binding (``user_id``/``role``).
        return may_resume and open_ and actor_allowed(cast(TokenRow, token), actor)

    return {
        "run": serializers.run_detail(
            run,
            stuck=_is_stuck(run, _stuck_cutoff()),
            registered=get_definition(run.name) is not None,
        ),
        "steps": [serializers.step_row(s) for s in steps],
        "waits": [serializers.wait_row(t, now=now) for t in tokens],
        "can": {
            "manage": principal.has(constants.PERM_MANAGE),
            "resume": {t.name: resumable(t) for t in tokens},
        },
    }
