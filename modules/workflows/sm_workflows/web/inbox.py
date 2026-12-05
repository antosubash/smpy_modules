"""The ``Workflows/Inbox`` props: the open waits this user may answer.

SQL narrows to the tokens whose binding matches (the same rule as
``actor_allowed``, plus the ``workflows.resume`` gate on unbound waits);
``actor_allowed`` then gives the final answer on each row, so the rule lives in
one place.
"""

from __future__ import annotations

import math
from typing import Any

from simple_module_core.access.resources import ResourcePrincipal
from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.api.resume import actor_allowed
from sm_workflows.core import constants
from sm_workflows.core.status import RunStatus
from sm_workflows.models import WorkflowRun, WorkflowToken
from sm_workflows.web import serializers
from sm_workflows.web.queries import Actor

__all__ = ["inbox_props"]


def _addressed_to(actor: Actor, may_resume: bool) -> Any:
    user, role = col(WorkflowToken.user_id), col(WorkflowToken.role)
    mine = and_(
        or_(user.is_(None), user == actor.id),
        or_(role.is_(None), role.in_(sorted(actor.roles))),
    )
    # A wait bound to nobody is open to anyone holding the raw token: the inbox
    # lists it only for those who may resume waits at all.
    return and_(mine, or_(user.is_not(None), role.is_not(None), may_resume))


async def inbox_props(
    db: AsyncSession, tenant: str, principal: ResourcePrincipal, page: int
) -> dict[str, Any]:
    actor = Actor.of(principal)
    where = (
        col(WorkflowToken.tenant_id) == tenant,
        col(WorkflowRun.tenant_id) == tenant,
        col(WorkflowToken.consumed_at).is_(None),
        col(WorkflowToken.expires_at) > utcnow(),
        col(WorkflowRun.status) == RunStatus.WAITING.value,
        _addressed_to(actor, principal.has(constants.PERM_RESUME)),
    )
    joined = col(WorkflowRun.id) == col(WorkflowToken.run_id)
    count = select(func.count()).select_from(WorkflowToken).join(WorkflowRun, joined).where(*where)
    total = int((await db.execute(count)).scalar_one())
    pages = max(1, math.ceil(total / constants.PAGE_SIZE))
    page = min(max(page, 1), pages)
    stmt = (
        select(WorkflowToken, WorkflowRun)
        .join(WorkflowRun, joined)
        .where(*where)
        .order_by(col(WorkflowToken.created_at).desc(), col(WorkflowToken.id).desc())
        .offset((page - 1) * constants.PAGE_SIZE)
        .limit(constants.PAGE_SIZE)
    )
    rows = (await db.execute(stmt)).all()
    return {
        "items": [
            _item(token, run)
            for token, run in rows
            if actor_allowed(token.user_id, token.role, actor)
        ],
        "page": page,
        "pages": pages,
        "total": total,
        "can": {"view": principal.has(constants.PERM_VIEW)},
    }


def _item(token: WorkflowToken, run: WorkflowRun) -> dict[str, Any]:
    return {
        "run_id": run.id,
        "workflow": run.name,
        "version": run.version,
        "wait": token.name,
        "created_at": serializers.iso(run.created_at),
        "expires_at": None
        if token.expires_at >= constants.NO_DEADLINE
        else serializers.iso(token.expires_at),
        "binding": {"user": token.user_id is not None, "role": token.role},
    }
