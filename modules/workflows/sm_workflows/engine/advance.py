"""``advance_run``: replay a run's workflow function from the top, under a
lease and a fence, until it completes, fails or suspends.

The engine owns its sessions: it commits the claim, then every step on its
own, so a crash loses at most the step in flight (at-least-once steps).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from enum import StrEnum
from typing import Any

from simple_module_core.runtime.context import sm_context
from simple_module_core.runtime.correlation import correlation_id, validated_correlation_id
from simple_module_core.runtime.datetimes import utcnow
from simple_module_core.runtime.leases import lease
from simple_module_db import all_tenants as unscoped
from simple_module_db import tenant_context
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import col

from sm_workflows.contracts.registry import _input_model, get_definition
from sm_workflows.contracts.serialization import dump_json
from sm_workflows.contracts.types import WorkflowError
from sm_workflows.core import tenancy
from sm_workflows.core.notifications import notify_parked_approval, notify_run_failed
from sm_workflows.core.status import ACTIVE, ErrorCode, RunStatus
from sm_workflows.core.worker import current_leases
from sm_workflows.engine import store
from sm_workflows.engine.context import RunContext
from sm_workflows.engine.suspend import FenceLost, RunFailed, Suspend
from sm_workflows.engine.tokens import has_delivery
from sm_workflows.models import WorkflowRun

__all__ = [
    "DEFAULT_LEASE_TTL",
    "AdvanceOutcome",
    "advance_run",
    "lease_name",
]

logger = logging.getLogger(__name__)

DEFAULT_LEASE_TTL = 300.0


class AdvanceOutcome(StrEnum):
    PROGRESSED = "progressed"
    """Suspended again after recording new steps."""
    SUSPENDED = "suspended"
    """Suspended with nothing new recorded (woken early, still waiting)."""
    COMPLETED = "completed"
    FAILED = "failed"
    BUSY = "busy"
    """Another advance holds the run (lease or fence)."""
    NOT_RUNNABLE = "not_runnable"
    """Terminal, or parked until a later ``wake_at`` with nothing delivered."""
    MISSING = "missing"


def lease_name(run_id: str) -> str:
    return f"workflows:run:{run_id}"


async def _tenant_of(session_factory: async_sessionmaker[AsyncSession], run_id: str) -> str | None:
    """The one cross-tenant read: which tenant the run belongs to."""
    with unscoped():
        async with session_factory() as db:
            stmt = tenancy.all_tenants(
                select(col(WorkflowRun.tenant_id)).where(col(WorkflowRun.id) == run_id)
            )
            return (await db.execute(stmt)).scalar_one_or_none()


async def advance_run(
    session_factory: async_sessionmaker[AsyncSession],
    run_id: str,
    *,
    lease_ttl: float = DEFAULT_LEASE_TTL,
) -> AdvanceOutcome:
    """Advance ``run_id`` once, strictly inside its own tenant."""
    tenant = await _tenant_of(session_factory, run_id)
    if tenant is None:
        return AdvanceOutcome.MISSING
    with tenant_context(tenant):
        async with session_factory() as db:
            return await _advance(db, run_id, lease_ttl)


async def _runnable(db: AsyncSession, run: store.RunSnapshot) -> bool:
    if run.status not in ACTIVE:
        return False
    if run.status not in (RunStatus.SLEEPING, RunStatus.WAITING):
        return True
    if run.wake_at is not None and run.wake_at <= utcnow():
        return True
    return run.status == RunStatus.WAITING and await has_delivery(db, run.id)


async def _advance(db: AsyncSession, run_id: str, lease_ttl: float) -> AdvanceOutcome:
    run = await store.load_run(db, run_id)
    if run is None:
        return AdvanceOutcome.MISSING
    runnable = await _runnable(db, run)
    await db.commit()  # end the read before anyone else's write
    if not runnable:
        return AdvanceOutcome.NOT_RUNNABLE
    held = lease(lease_name(run_id), lease_ttl, blocking=False, backend=current_leases())
    if not await held.acquire():
        return AdvanceOutcome.BUSY
    parked_wait: tuple[str, str | None] | None = None
    failed_info: tuple[int, dict[str, Any]] | None = None
    try:
        fence = max(held.fence or 0, run.fence + 1)
        now = utcnow()
        if not await store.claim(db, run_id, run.fence, fence, now):
            await db.rollback()
            return AdvanceOutcome.BUSY
        await db.commit()
        steps = [store.record_of(s) for s in await store.load_steps(db, run_id)]
        await db.commit()
        ctx = RunContext(db, run, fence, now, steps, held)
        outcome, parked_wait, failed_info = await _execute(ctx)
    finally:
        await held.release()
    if parked_wait is not None:
        wait_name, wait_id = parked_wait
        await notify_parked_approval(
            db,
            tenant_id=run.tenant_id,
            run_id=run_id,
            run_name=run.name,
            wait_name=wait_name,
            occurrence_id=wait_id,
        )
    elif failed_info is not None:
        fail_fence, fail_error = failed_info
        await notify_run_failed(
            db,
            tenant_id=run.tenant_id,
            run_id=run_id,
            run_name=run.name,
            fence=fail_fence,
            initiator_user_id=run.initiator_user_id,
            error=fail_error,
        )
    return outcome


def _resolve(run: store.RunSnapshot) -> tuple[Callable[..., Any], Any] | RunFailed:
    definition = get_definition(run.name)
    if definition is None:
        return RunFailed(ErrorCode.DEFINITION_MISSING, f"no workflow named {run.name!r}")
    if run.version == definition.version:
        return definition.fn, definition.input_model
    previous = definition.previous_versions.get(run.version)
    if previous is None:
        return RunFailed(
            ErrorCode.VERSION_MISMATCH,
            f"run is version {run.version}; {run.name!r} is version {definition.version} "
            "and keeps no previous_versions entry for it",
        )
    return previous, _input_model(previous)


async def _execute(
    ctx: RunContext,
) -> tuple[AdvanceOutcome, tuple[str, str | None] | None, tuple[int, dict[str, Any]] | None]:
    run = ctx.run
    resolved = _resolve(run)
    if isinstance(resolved, RunFailed):
        return await _fail(ctx, resolved)
    fn, input_model = resolved
    ctx_token = sm_context.put_many({"workflow_run_id": run.id, "workflow": run.name})
    corr_token = correlation_id.set(validated_correlation_id(run.correlation_id) or "")
    try:
        result = await fn(ctx, input_model.model_validate(run.input))
        output = dump_json(result)
    except Suspend as sig:
        parked = (sig.wait_name, sig.wait_id) if sig.wait_name is not None else None
        return (
            (AdvanceOutcome.PROGRESSED if ctx.progressed else AdvanceOutcome.SUSPENDED),
            parked,
            None,
        )
    except FenceLost:
        logger.info("workflows: run %s lost its fence mid-advance", run.id)
        return AdvanceOutcome.BUSY, None, None
    except RunFailed as failed:
        return await _fail(ctx, failed)
    except WorkflowError as exc:
        return await _fail(ctx, RunFailed(ErrorCode.STEP_FAILED, str(exc)))
    except Exception as exc:
        await ctx.db.rollback()  # whatever the failed statement left half-done
        message = f"{type(exc).__name__}: {exc}"
        return await _fail(ctx, RunFailed(ErrorCode.STEP_FAILED, message))
    finally:
        correlation_id.reset(corr_token)
        sm_context.reset(ctx_token)
    return (
        await _finish(
            ctx, RunStatus.COMPLETED, AdvanceOutcome.COMPLETED, output=output, attempts=0
        ),
        None,
        None,
    )


async def _fail(
    ctx: RunContext, failed: RunFailed
) -> tuple[AdvanceOutcome, None, tuple[int, dict[str, Any]] | None]:
    """Dead-letter the run (with any step row already written in this transaction)."""
    logger.warning("workflows: run %s (%s) failed: %s", ctx.run.id, ctx.run.name, failed.code.value)
    error = failed.error()
    outcome = await _finish(ctx, RunStatus.FAILED, AdvanceOutcome.FAILED, error=error)
    info = (ctx.fence, error) if outcome is AdvanceOutcome.FAILED else None
    return outcome, None, info


async def _finish(
    ctx: RunContext, status: RunStatus, outcome: AdvanceOutcome, **fields: Any
) -> AdvanceOutcome:
    """Fenced terminal write and commit; ``BUSY`` (rolled back) if the fence is gone."""
    ok = await store.set_status(
        ctx.db, ctx.run.id, ctx.fence, status.value, finished_at=utcnow(), wake_at=None, **fields
    )
    if not ok:
        await ctx.db.rollback()
        return AdvanceOutcome.BUSY
    await ctx.db.commit()
    return outcome
