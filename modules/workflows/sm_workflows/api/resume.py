"""``resume`` and ``resume_by_name``: deliver a payload through a single-use token.

Every refusal - unknown, expired, consumed, another tenant's, the wrong
actor, a finished run - is the same ``NotFound``, so resume is no oracle.
"""

from __future__ import annotations

from dataclasses import dataclass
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


def actor_allowed(row: tokens.TokenRow, principal: Any) -> bool:
    """A bound token resumes only for its user (``principal.id``) and/or a
    holder of its role (``principal.roles``); an unbound one for anyone
    holding the raw token."""
    if row.user_id is None and row.role is None:
        return True
    if principal is None:
        return False
    if row.user_id is not None and str(getattr(principal, "id", "")) != row.user_id:
        return False
    return row.role is None or row.role in (getattr(principal, "roles", None) or ())


async def _run_status(db: AsyncSession, run_id: str, *, lock: bool = False) -> str | None:
    stmt = select(col(WorkflowRun.status)).where(col(WorkflowRun.id) == run_id)
    if lock:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


async def _deliver(
    db: AsyncSession, row: tokens.TokenRow | None, payload: Any, principal: Any, tenant: str
) -> ResumeResult:
    if row is None or not actor_allowed(row, principal):
        return NotFound()
    document = dump_json(payload)
    # Lock order: the run, then the token - the engine's own order. On SQLite
    # the lock is a no-op and the consume below takes the write lock instead.
    if await _run_status(db, row.run_id, lock=True) not in ACTIVE:
        return NotFound()
    if not await tokens.consume(db, row.id, document):
        return NotFound()
    # Read again now that this transaction holds the write: an advance that
    # parks the run after this commits will see the payload itself.
    if await _run_status(db, row.run_id) == RunStatus.WAITING:
        schedule_advance(db, _Ref(row.run_id, tenant))
        return Delivered(run_id=row.run_id)
    return Pending(run_id=row.run_id)


@dataclass(frozen=True)
class _Ref:
    id: str
    tenant_id: str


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
    db: AsyncSession, run_id: str, name: str, payload: Any, *, principal: Any
) -> ResumeResult:
    """Deliver ``payload`` to the wait ``name`` of ``run_id`` (the admin form).

    Always needs a ``principal``: this path has no raw token, so an unbound
    wait would otherwise be open to any caller. The route on top also checks
    ``workflows.resume``.
    """
    if principal is None:
        return NotFound()
    tenant = bound_tenant()
    row = await tokens.get_token(db, run_id, name, tenant_id=tenant)
    return await _deliver(db, row, payload, principal, tenant)
