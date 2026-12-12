"""The sweep watchdog: wake due runs, relaunch lost ones, fail stuck ones.

Runs every 30 s (Celery beat ``workflows.sweep`` and the framework
``ScheduledJob`` of the same name). The only cross-tenant read is the list of
tenants that have active runs; every row it touches is read and written under
that row's own tenant, one tenant (and one commit) at a time.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import all_tenants as unscoped
from simple_module_db import no_tenant
from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import col

from sm_workflows.core import tenancy
from sm_workflows.core.constants import STUCK_AFTER_MINUTES
from sm_workflows.core.notifications import notifications_available, notify_run_failed
from sm_workflows.core.status import ACTIVE_VALUES, ErrorCode, RunStatus
from sm_workflows.engine import tokens
from sm_workflows.engine.dispatch import schedule_advance
from sm_workflows.models import WorkflowRun

__all__ = [
    "DEFAULT_LOST_AFTER",
    "DEFAULT_MAX_ATTEMPTS",
    "DEFAULT_STUCK_AFTER",
    "SweepSummary",
    "sweep",
]

logger = logging.getLogger(__name__)

DEFAULT_STUCK_AFTER: Final = timedelta(minutes=STUCK_AFTER_MINUTES)
DEFAULT_LOST_AFTER: Final = timedelta(seconds=60)
DEFAULT_MAX_ATTEMPTS: Final = 5
BATCH: Final = 500
"""Most rows of one kind one tenant gets per sweep; the next sweep takes the rest."""


@dataclass(frozen=True)
class SweepSummary:
    woken: int = 0
    """Sleeping or waiting runs whose ``wake_at`` passed."""
    relaunched: int = 0
    """Pending runs whose first advance was lost, waiting runs whose delivery
    advance was lost, and stalled running runs."""
    stuck_failed: int = 0
    """Stalled running runs out of re-advances, failed with ``stuck``."""

    def __add__(self, other: SweepSummary) -> SweepSummary:
        return SweepSummary(
            self.woken + other.woken,
            self.relaunched + other.relaunched,
            self.stuck_failed + other.stuck_failed,
        )


@dataclass(frozen=True)
class _Limits:
    now: datetime
    stuck_after: timedelta
    lost_after: timedelta
    max_attempts: int


@dataclass(frozen=True)
class _StuckFailure:
    run_id: str
    run_name: str
    fence: int
    initiator_user_id: str | None
    error: dict[str, Any]


async def _active_tenants(session_factory: async_sessionmaker[AsyncSession]) -> list[str]:
    """The one cross-tenant read: which tenants have active runs."""
    with unscoped():
        async with session_factory() as db:
            stmt = tenancy.all_tenants(
                select(col(WorkflowRun.tenant_id))
                .where(col(WorkflowRun.status).in_(ACTIVE_VALUES))
                .distinct()
            )
            return sorted((await db.execute(stmt)).scalars())


async def sweep(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    now: datetime | None = None,
    stuck_after: timedelta = DEFAULT_STUCK_AFTER,
    lost_after: timedelta = DEFAULT_LOST_AFTER,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> SweepSummary:
    """Enqueue an advance for every run that should make progress and doesn't.

    - ``sleeping``/``waiting`` with ``wake_at <= now``: woken;
    - ``pending`` not touched for ``lost_after``: its send was lost, relaunched;
    - ``waiting`` with a delivered payload, not touched for ``lost_after``:
      the advance ``resume`` sent was lost, relaunched;
    - ``running`` with no heartbeat for ``stuck_after``: relaunched, or failed
      with ``stuck`` once it has had ``max_attempts`` advances since it last
      suspended.

    A run whose definition is gone is still woken: its advance dead-letters it
    with ``definition_missing``, after which it is terminal and never swept again.
    """
    limits = _Limits(now or utcnow(), stuck_after, lost_after, max_attempts)
    total = SweepSummary()
    with no_tenant():
        for tenant in await _active_tenants(session_factory):
            if not tenancy.valid_tenant(tenant):
                logger.warning("workflows: sweep skips runs with invalid tenant %r", tenant)
                continue
            try:
                with tenancy.tenant_scope(tenant):
                    total += await _sweep_tenant(session_factory, tenant, limits)
            except Exception:
                logger.exception("workflows: sweep failed for tenant %r", tenant)
    if total != SweepSummary():
        logger.info(
            "workflows: sweep woke %d, relaunched %d, failed %d stuck",
            total.woken,
            total.relaunched,
            total.stuck_failed,
        )
    return total


async def _ids(db: AsyncSession, *where: Any) -> list[str]:
    stmt = select(col(WorkflowRun.id)).where(*where).order_by(col(WorkflowRun.id)).limit(BATCH)
    return list((await db.execute(stmt)).scalars())


async def _sweep_tenant(
    session_factory: async_sessionmaker[AsyncSession], tenant: str, limits: _Limits
) -> SweepSummary:
    mine = col(WorkflowRun.tenant_id) == tenant
    status = col(WorkflowRun.status)
    async with session_factory() as db:
        due = await _ids(
            db,
            mine,
            status.in_([RunStatus.SLEEPING.value, RunStatus.WAITING.value]),
            col(WorkflowRun.wake_at) <= limits.now,
        )
        lost = await _ids(
            db,
            mine,
            status == RunStatus.PENDING.value,
            col(WorkflowRun.updated_at) <= limits.now - limits.lost_after,
        )
        lost += await _ids(
            db,
            mine,
            status == RunStatus.WAITING.value,
            col(WorkflowRun.updated_at) <= limits.now - limits.lost_after,
            tokens.delivered(col(WorkflowRun.id)),
        )
        relaunch, stuck_failures = await _stalled(db, mine, limits)
        if lost:
            # Restart the clock: a run is resent once per ``lost_after``, not every sweep.
            await db.execute(
                update(WorkflowRun)
                .where(
                    col(WorkflowRun.id).in_(lost),
                    status.in_([RunStatus.PENDING.value, RunStatus.WAITING.value]),
                )
                .values(updated_at=limits.now)
                .execution_options(synchronize_session=False)
            )
        for run_id in (*due, *lost, *relaunch):
            schedule_advance(db, run_id, tenant)
        await db.commit()
    if stuck_failures and notifications_available():
        async with session_factory() as db:
            for failure in stuck_failures:
                await notify_run_failed(
                    db,
                    tenant_id=tenant,
                    run_id=failure.run_id,
                    run_name=failure.run_name,
                    fence=failure.fence,
                    initiator_user_id=failure.initiator_user_id,
                    error=failure.error,
                )
    return SweepSummary(len(due), len(lost) + len(relaunch), len(stuck_failures))


async def _stalled(
    db: AsyncSession, mine: Any, limits: _Limits
) -> tuple[list[str], list[_StuckFailure]]:
    """Running runs with a stale heartbeat: the ids to relaunch, and the ones
    failed ``stuck`` (fenced on the values read, so a live advance that
    heartbeats in between is left alone)."""
    cutoff = limits.now - limits.stuck_after
    heartbeat = col(WorkflowRun.heartbeat_at)
    stale = or_(
        heartbeat <= cutoff,
        and_(heartbeat.is_(None), col(WorkflowRun.updated_at) <= cutoff),
    )
    stmt = (
        select(
            col(WorkflowRun.id),
            col(WorkflowRun.name),
            col(WorkflowRun.fence),
            col(WorkflowRun.attempts),
            col(WorkflowRun.initiator_user_id),
        )
        .where(mine, col(WorkflowRun.status) == RunStatus.RUNNING.value, stale)
        .order_by(col(WorkflowRun.id))
        .limit(BATCH)
    )
    relaunch: list[str] = []
    failed: list[_StuckFailure] = []
    for run_id, run_name, fence, attempts, initiator_user_id in (await db.execute(stmt)).all():
        if attempts < limits.max_attempts:
            relaunch.append(run_id)
            continue
        error = {
            "code": ErrorCode.STUCK.value,
            "step": None,
            "message": f"no progress after {attempts} advances",
        }
        result = await db.execute(
            update(WorkflowRun)
            .where(
                col(WorkflowRun.id) == run_id,
                col(WorkflowRun.fence) == fence,
                col(WorkflowRun.status) == RunStatus.RUNNING.value,
                stale,
            )
            .values(
                status=RunStatus.FAILED.value,
                error=error,
                finished_at=limits.now,
                wake_at=None,
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount == 1:  # type: ignore[attr-defined]
            logger.warning("workflows: run %s failed: stuck after %d advances", run_id, attempts)
            failed.append(_StuckFailure(run_id, run_name, fence, initiator_user_id, error))
    return relaunch, failed
