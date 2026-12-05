"""The ``Workflows/Approve`` props: what an emailed approval link shows.

The token is looked up by hash and never consumed here. Every state in which
the link cannot be answered (unknown, expired, consumed, another tenant's, the
wrong actor, a finished run) is the same ``{"valid": False}``, so the page is
no oracle for which tokens exist.
"""

from __future__ import annotations

from typing import Any

from simple_module_core.access.resources import ResourcePrincipal
from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy.ext.asyncio import AsyncSession

from sm_workflows.api.resume import actor_allowed
from sm_workflows.core import constants
from sm_workflows.core.status import ACTIVE
from sm_workflows.engine import tokens
from sm_workflows.web import serializers
from sm_workflows.web.queries import Actor, load_run

__all__ = ["approve_props"]


async def approve_props(
    db: AsyncSession, tenant: str, raw: str | None, principal: ResourcePrincipal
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
    return {
        "valid": True,
        "token": raw,
        "wait": {
            "name": row.name,
            "expires_at": None
            if row.expires_at >= constants.NO_DEADLINE
            else serializers.iso(row.expires_at),
            "binding": {"user": row.user_id is not None, "role": row.role},
        },
        "run": {
            "id": run.id,
            "name": run.name,
            "version": run.version,
            "created_at": serializers.iso(run.created_at),
            "initiator_user_id": run.initiator_user_id,
            "input": run.input,
        },
        "can": {"view": principal.has(constants.PERM_VIEW)},
    }
