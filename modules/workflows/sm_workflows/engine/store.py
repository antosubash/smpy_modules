"""Reads and fenced writes of runs and steps. Nothing here commits.

Every write the engine makes while it owns a run goes through :func:`fenced`:
``WHERE id = :id AND fence = :fence AND status = 'running'``. A holder whose
lease expired (its fence was bumped by a newer advance), or a run cancelled
under it, matches no row and the write is refused.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.core.status import ACTIVE, RunStatus, StepKind, StepStatus
from sm_workflows.models import WorkflowRun, WorkflowStep

__all__ = [
    "RunSnapshot",
    "StepRecord",
    "claim",
    "fenced",
    "load_run",
    "load_steps",
    "set_status",
    "touch",
    "write_step",
]


@dataclass(frozen=True)
class RunSnapshot:
    """The run as one advance read it (plain values: no ORM state to go stale)."""

    id: str
    tenant_id: str
    name: str
    version: int
    status: str
    input: Any
    wake_at: datetime | None
    fence: int
    initiator_user_id: str | None
    correlation_id: str | None


@dataclass
class StepRecord:
    """One recorded call, as replay compares and returns it."""

    id: int | None
    seq: int
    name: str
    kind: str
    status: str
    output: Any
    attempts: int


def _no_sync(stmt: Any) -> Any:
    return stmt.execution_options(synchronize_session=False)


async def load_run(db: AsyncSession, run_id: str) -> RunSnapshot | None:
    run = (
        await db.execute(
            select(WorkflowRun)
            .where(col(WorkflowRun.id) == run_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if run is None:
        return None
    return RunSnapshot(
        id=run.id,
        tenant_id=run.tenant_id,
        name=run.name,
        version=run.version,
        status=run.status,
        input=run.input,
        wake_at=run.wake_at,
        fence=run.fence,
        initiator_user_id=run.initiator_user_id,
        correlation_id=run.correlation_id,
    )


async def load_steps(db: AsyncSession, run_id: str) -> list[WorkflowStep]:
    """The run's recorded calls in ``seq`` order."""
    stmt = (
        select(WorkflowStep)
        .where(col(WorkflowStep.run_id) == run_id)
        .order_by(col(WorkflowStep.seq))
        .execution_options(populate_existing=True)
    )
    return list((await db.execute(stmt)).scalars())


def record_of(step: WorkflowStep) -> StepRecord:
    return StepRecord(
        id=step.id,
        seq=step.seq,
        name=step.name,
        kind=step.kind,
        status=step.status,
        output=step.output,
        attempts=step.attempts,
    )


async def claim(
    db: AsyncSession, run_id: str, observed_fence: int, fence: int, now: datetime
) -> bool:
    """Take the run for one advance: compare-and-set the fence the caller read.

    ``attempts`` counts advances since the run last reached a suspension point
    (the sweep's stuck detection); a suspension resets it.
    """
    stmt = (
        update(WorkflowRun)
        .where(
            col(WorkflowRun.id) == run_id,
            col(WorkflowRun.fence) == observed_fence,
            col(WorkflowRun.status).in_([s.value for s in ACTIVE]),
        )
        .values(
            fence=fence,
            status=RunStatus.RUNNING.value,
            heartbeat_at=now,
            attempts=col(WorkflowRun.attempts) + 1,
        )
    )
    return (await db.execute(_no_sync(stmt))).rowcount == 1  # type: ignore[attr-defined]


def fenced(run_id: str, fence: int) -> Any:
    """``UPDATE workflows_run`` limited to the advance that holds ``fence``."""
    return _no_sync(
        update(WorkflowRun).where(
            col(WorkflowRun.id) == run_id,
            col(WorkflowRun.fence) == fence,
            col(WorkflowRun.status) == RunStatus.RUNNING.value,
        )
    )


async def set_status(db: AsyncSession, run_id: str, fence: int, status: str, **fields: Any) -> bool:
    """Fenced status change; ``False`` when ``fence`` no longer owns the run."""
    result = await db.execute(fenced(run_id, fence).values(status=status, **fields))
    return result.rowcount == 1  # type: ignore[attr-defined]


async def touch(db: AsyncSession, run_id: str, fence: int) -> bool:
    """Fenced heartbeat. Also takes the run's row lock (Postgres) or the write
    lock (SQLite) before the writes that follow it in the transaction."""
    result = await db.execute(fenced(run_id, fence).values(heartbeat_at=utcnow()))
    return result.rowcount == 1  # type: ignore[attr-defined]


async def write_step(
    db: AsyncSession,
    run_id: str,
    fence: int,
    *,
    seq: int,
    name: str,
    kind: StepKind,
    status: StepStatus,
    output: Any = None,
    error: str | None = None,
    attempts: int = 1,
    existing: StepRecord | None = None,
) -> StepRecord | None:
    """Insert (or, given ``existing``, update) the step row, fenced.

    ``None`` when the fence check fails: nothing is written.
    """
    if not await touch(db, run_id, fence):
        return None
    finished = None if status is StepStatus.WAITING else utcnow()
    if existing is not None and existing.id is not None:
        await db.execute(
            _no_sync(
                update(WorkflowStep)
                .where(col(WorkflowStep.id) == existing.id)
                .values(
                    status=status.value,
                    output=output,
                    error=error,
                    attempts=attempts,
                    finished_at=finished,
                )
            )
        )
        step_id: int | None = existing.id
    else:
        row = WorkflowStep(
            run_id=run_id,
            seq=seq,
            name=name,
            kind=kind.value,
            status=status.value,
            output=output,
            error=error,
            attempts=attempts,
            finished_at=finished,
        )
        db.add(row)
        await db.flush()
        step_id = row.id
    return StepRecord(step_id, seq, name, kind.value, status.value, output, attempts)
