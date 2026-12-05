"""``resume`` and ``resume_by_name``: deliver a payload through a single-use token.

Every refusal - unknown, expired, consumed, another tenant's, the wrong
actor, a finished run - is the same ``NotFound``, so resume is no oracle.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.contracts.serialization import dump_json
from sm_workflows.contracts.types import Delivered, NotFound, Pending, ResumeResult
from sm_workflows.core.status import ACTIVE, RunStatus
from sm_workflows.core.tenancy import bound_tenant
from sm_workflows.engine import tokens
from sm_workflows.engine.dispatch import schedule_advance
from sm_workflows.models import WorkflowRun

__all__ = ["actor_allowed", "resume", "resume_by_name"]


def actor_allowed(user_id: str | None, role: str | None, principal: Any) -> bool:
    """A token bound to ``user_id`` and/or ``role`` resumes only for that user
    (``principal.id``) and/or a holder of that role (``principal.roles``); an
    unbound one for anyone holding the raw token."""
    if user_id is None and role is None:
        return True
    if principal is None:
        return False
    if user_id is not None and str(getattr(principal, "id", "")) != user_id:
        return False
    return role is None or role in (getattr(principal, "roles", None) or ())


async def _run_status(db: AsyncSession, run_id: str, *, lock: bool = False) -> str | None:
    stmt = select(col(WorkflowRun.status)).where(col(WorkflowRun.id) == run_id)
    if lock:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


async def _deliver(
    db: AsyncSession,
    row: tokens.TokenRow | None,
    payload: Any,
    principal: Any,
    tenant: str,
    *,
    allow_unbound: bool = True,
) -> ResumeResult:
    if row is None:
        return NotFound()
    # Checked on the very row consumed below, so no other read can disagree with it.
    if row.user_id is None and row.role is None and not allow_unbound:
        return NotFound()
    if not actor_allowed(row.user_id, row.role, principal):
        return NotFound()
    document = dump_json(payload)
    # Lock order: the run, then the token - the engine's own order. On SQLite
    # the lock is a no-op and the consume below takes the write lock instead.
    if await _run_status(db, row.run_id, lock=True) not in ACTIVE:
        return NotFound()
    if not await tokens.consume(db, row, document):
        return NotFound()
    # Read again now that this transaction holds the write: an advance that
    # parks the run after this commits will see the payload itself.
    if await _run_status(db, row.run_id) == RunStatus.WAITING:
        schedule_advance(db, row.run_id, tenant)
        return Delivered(run_id=row.run_id)
    return Pending(run_id=row.run_id)


async def resume(
    db: AsyncSession, raw_token: str, payload: Any, *, principal: Any = None
) -> ResumeResult:
    """Deliver ``payload`` through ``raw_token``; joins the caller's transaction."""
    if not isinstance(raw_token, str) or not raw_token:
        return NotFound()
    tenant = bound_tenant()
    row = await tokens.get_token_by_hash(db, tokens.hash_token(raw_token), tenant)
    return await _deliver(db, row, payload, principal, tenant)


async def resume_by_name(
    db: AsyncSession,
    run_id: str,
    name: str,
    payload: Any,
    *,
    principal: Any,
    allow_unbound: bool = True,
) -> ResumeResult:
    """Deliver ``payload`` to the wait ``name`` of ``run_id`` (the admin form).

    Always needs a ``principal``: this path has no raw token, so an unbound
    wait would otherwise be open to any caller. The route on top also checks
    ``workflows.resume``. ``allow_unbound=False`` refuses a wait bound to nobody
    (``NotFound``, token untouched) for callers without that permission.
    """
    if principal is None:
        return NotFound()
    tenant = bound_tenant()
    row = await tokens.get_token(db, run_id, name, tenant_id=tenant)
    return await _deliver(db, row, payload, principal, tenant, allow_unbound=allow_unbound)
