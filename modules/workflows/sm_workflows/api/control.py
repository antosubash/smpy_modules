"""Operator controls: cancel, retry a dead letter, replay from a step.

Each joins the caller's transaction and never commits. Cancel needs no fence:
it moves the run out of ``running``, and every engine write requires
``running``, so an advance in flight gives up at its next write.
"""

from __future__ import annotations

from typing import Any

from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import case, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.contracts.types import DEFAULT_TOKEN_TTL
from sm_workflows.core.status import ACTIVE_VALUES, ErrorCode, RunStatus, StepKind, StepStatus
from sm_workflows.core.tenancy import bound_tenant
from sm_workflows.engine import tokens
from sm_workflows.engine.dispatch import schedule_advance
from sm_workflows.engine.waits import TOKEN_STEP_PREFIX
from sm_workflows.models import WorkflowRun, WorkflowStep, WorkflowToken

__all__ = ["cancel", "replay_from", "retry"]

_NO_SYNC = {"synchronize_session": False}


async def _update_run(db: AsyncSession, run_id: str, *where: Any, **values: Any) -> bool:
    stmt = (
        update(WorkflowRun)
        .where(col(WorkflowRun.id) == run_id, *where)
        .values(**values)
        .execution_options(**_NO_SYNC)
    )
    return (await db.execute(stmt)).rowcount == 1  # type: ignore[attr-defined]


_RESET: dict[str, Any] = {
    "status": RunStatus.PENDING.value,
    "attempts": 0,
    "error": None,
    "output": None,
    "finished_at": None,
    "wake_at": None,
}


async def cancel(db: AsyncSession, run_id: str) -> bool:
    """Cancel an active run and expire its unconsumed tokens; ``False`` if not active."""
    bound_tenant()
    cancelled = await _update_run(
        db,
        run_id,
        col(WorkflowRun.status).in_(ACTIVE_VALUES),
        status=RunStatus.CANCELLED.value,
        error={"code": ErrorCode.CANCELLED.value},
        finished_at=utcnow(),
        wake_at=None,
    )
    if cancelled:
        await tokens.close_token(db, run_id)
    return cancelled


async def retry(db: AsyncSession, run_id: str) -> bool:
    """A ``failed`` run back to ``pending`` with fresh attempts: its completed
    steps replay from storage, the failed one runs again."""
    tenant = bound_tenant()
    if not await _update_run(
        db, run_id, col(WorkflowRun.status) == RunStatus.FAILED.value, **_RESET
    ):
        return False
    await db.execute(
        delete(WorkflowStep)
        .where(
            col(WorkflowStep.run_id) == run_id,
            col(WorkflowStep.status) == StepStatus.FAILED.value,
        )
        .execution_options(**_NO_SYNC)
    )
    schedule_advance(db, run_id, tenant)
    return True


async def replay_from(db: AsyncSession, run_id: str, seq: int) -> bool:
    """Forget the steps from ``seq`` on and run the tail again.

    Applies to a run that is neither being advanced right now nor cancelled
    (a cancel is final), and only to a ``seq`` the run has recorded.

    A token recorded in the tail goes with it (replay mints a new one); a
    wait in the tail whose token was minted earlier gets that token back
    unconsumed, with a fresh default TTL - except an implicit token of a wait
    with no timeout, which keeps never expiring (``tokens.NO_DEADLINE``).
    """
    tenant = bound_tenant()
    recorded = (
        select(col(WorkflowStep.id))
        .where(col(WorkflowStep.run_id) == run_id, col(WorkflowStep.seq) == seq)
        .exists()
    )
    if seq < 0 or not await _update_run(
        db,
        run_id,
        col(WorkflowRun.status).not_in((RunStatus.RUNNING.value, RunStatus.CANCELLED.value)),
        recorded,
        **_RESET,
    ):
        return False
    tail = (
        await db.execute(
            select(col(WorkflowStep.name), col(WorkflowStep.kind)).where(
                col(WorkflowStep.run_id) == run_id, col(WorkflowStep.seq) >= seq
            )
        )
    ).all()
    dropped = {
        name.removeprefix(TOKEN_STEP_PREFIX) for name, kind in tail if kind == StepKind.TOKEN
    }
    reopened = {name for name, kind in tail if kind == StepKind.WAIT} - dropped
    await db.execute(
        delete(WorkflowStep)
        .where(col(WorkflowStep.run_id) == run_id, col(WorkflowStep.seq) >= seq)
        .execution_options(**_NO_SYNC)
    )
    token_of_run = col(WorkflowToken.run_id) == run_id
    if dropped:
        await db.execute(
            delete(WorkflowToken)
            .where(token_of_run, col(WorkflowToken.name).in_(dropped))
            .execution_options(**_NO_SYNC)
        )
    if reopened:
        await db.execute(
            update(WorkflowToken)
            .where(token_of_run, col(WorkflowToken.name).in_(reopened))
            .values(
                consumed_at=None,
                payload=None,
                expires_at=case(
                    (col(WorkflowToken.expires_at) == tokens.NO_DEADLINE, tokens.NO_DEADLINE),
                    else_=utcnow() + DEFAULT_TOKEN_TTL,
                ),
            )
            .execution_options(**_NO_SYNC)
        )
    schedule_advance(db, run_id, tenant)
    return True
