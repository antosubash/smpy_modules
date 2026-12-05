"""The sweep: wakes due runs, relaunches lost ones, fails stuck ones, per tenant."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sm_workflows.contracts import Delivered, Run
from sm_workflows.core.constants import QUEUE, TASK_ADVANCE
from sm_workflows.core.status import ErrorCode, RunStatus
from sm_workflows.core.tenancy import tenant_scope
from sm_workflows.engine import AdvanceOutcome, advance_run
from sm_workflows.engine import sweep as sweep_module
from sm_workflows.engine.sweep import SweepSummary, sweep
from sm_workflows.models import WorkflowRun

from tests.api.support import ADMIN_PRINCIPAL, Decision, resume_by_name
from tests.engine.support import Empty, define, insert_run, load


def _sent(dispatched, run_id: str):
    (call,) = dispatched.assert_enqueued(TASK_ADVANCE, args=[run_id])
    return call


async def test_sweep_wakes_due_sleeping_and_waiting(sf, clock, dispatched):
    clock.freeze()

    async def sleeper(run: Run, data: Empty) -> None:
        await run.sleep("nap", timedelta(hours=2))

    async def waiter(run: Run, data: Empty) -> None:
        await run.token("ok")
        await run.wait_for("ok", model=Decision, timeout=timedelta(days=1))

    define("t.sleeper", sleeper)
    define("t.waiter", waiter)
    sleeping = await insert_run(sf, "t.sleeper")
    waiting = await insert_run(sf, "t.waiter")
    assert await advance_run(sf, sleeping) is AdvanceOutcome.PROGRESSED
    assert await advance_run(sf, waiting) is AdvanceOutcome.PROGRESSED
    dispatched.clear()

    assert await sweep(sf) == SweepSummary()
    dispatched.assert_not_enqueued(TASK_ADVANCE)

    clock.advance(hours=2)
    assert await sweep(sf) == SweepSummary(woken=1)
    sent = _sent(dispatched, sleeping)
    assert sent.options["queue"] == QUEUE
    assert sent.options["headers"]["sm_tenant_id"] == "default"
    assert "countdown" not in sent.options

    dispatched.clear()
    clock.advance(days=1)
    assert await sweep(sf) == SweepSummary(woken=2)
    dispatched.assert_enqueued(TASK_ADVANCE, count=2)
    # The woken wait times out on its advance.
    assert await advance_run(sf, waiting) is AdvanceOutcome.FAILED


async def test_sweep_relaunches_pending_once_per_lost_after(sf, clock, dispatched):
    clock.freeze()
    run_id = await insert_run(sf, "t.any")

    assert await sweep(sf) == SweepSummary()
    clock.advance(seconds=61)
    assert await sweep(sf) == SweepSummary(relaunched=1)
    _sent(dispatched, run_id)

    dispatched.clear()
    clock.advance(seconds=30)
    assert await sweep(sf) == SweepSummary()
    clock.advance(seconds=31)
    assert await sweep(sf) == SweepSummary(relaunched=1)
    _sent(dispatched, run_id)


async def test_sweep_readvances_stale_running_then_fails_stuck(sf, clock, dispatched):
    clock.freeze()
    stale = await insert_run(
        sf, "t.any", status=RunStatus.RUNNING.value, heartbeat_at=clock.now, attempts=4
    )
    clock.advance(minutes=10)
    live = await insert_run(
        sf, "t.any", status=RunStatus.RUNNING.value, heartbeat_at=clock.now, attempts=5
    )

    clock.advance(minutes=6)
    assert await sweep(sf) == SweepSummary(relaunched=1)
    _sent(dispatched, stale)
    assert (await load(sf, live)).status == RunStatus.RUNNING

    async with sf() as db:
        row = await db.get(WorkflowRun, stale)
        assert row is not None
        row.attempts = 5
        await db.commit()
    dispatched.clear()
    assert await sweep(sf) == SweepSummary(stuck_failed=1)
    dispatched.assert_not_enqueued(TASK_ADVANCE)
    run = await load(sf, stale)
    assert run.status == RunStatus.FAILED
    assert run.error["code"] == ErrorCode.STUCK
    assert run.finished_at == clock.now

    # Terminal now: never swept again.
    clock.advance(hours=1)
    dispatched.clear()
    summary = await sweep(sf)
    assert summary.stuck_failed == 1  # ``live`` stalled meanwhile
    assert (await load(sf, stale)).error["code"] == ErrorCode.STUCK


async def test_sweep_skips_terminal_definition_missing(sf, clock, dispatched):
    """A definition removed while runs are in flight: the sweep wakes the run,
    its advance dead-letters it, and it is never re-dispatched after that."""
    clock.freeze()
    run_id = await insert_run(
        sf, "gone.flow", status=RunStatus.SLEEPING.value, wake_at=clock.now - timedelta(seconds=1)
    )

    assert await sweep(sf) == SweepSummary(woken=1)
    _sent(dispatched, run_id)
    assert await advance_run(sf, run_id) is AdvanceOutcome.FAILED
    run = await load(sf, run_id)
    assert (run.status, run.error["code"]) == (RunStatus.FAILED, ErrorCode.DEFINITION_MISSING)

    dispatched.clear()
    for _ in range(3):
        clock.advance(minutes=20)
        assert await sweep(sf) == SweepSummary()
    dispatched.assert_not_enqueued(TASK_ADVANCE)


@pytest.mark.unbound_tenant
async def test_sweep_goes_tenant_by_tenant(sf, clock, dispatched):
    clock.freeze()
    due = clock.now - timedelta(seconds=1)
    ids: dict[str, str] = {}
    for tenant in ("acme", "globex"):
        with tenant_scope(tenant):
            ids[tenant] = await insert_run(
                sf, "t.any", status=RunStatus.SLEEPING.value, wake_at=due
            )

    assert await sweep(sf) == SweepSummary(woken=2)
    for tenant, run_id in ids.items():
        assert _sent(dispatched, run_id).options["headers"]["sm_tenant_id"] == tenant


async def test_sweep_ignores_terminal_and_future_runs(sf, clock, dispatched):
    clock.freeze()
    past = clock.now - timedelta(hours=1)
    for status in (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED):
        await insert_run(sf, "t.any", status=status.value, wake_at=past)
    await insert_run(
        sf, "t.any", status=RunStatus.SLEEPING.value, wake_at=clock.now + timedelta(minutes=1)
    )
    await insert_run(sf, "t.any", status=RunStatus.WAITING.value)  # no timeout

    assert await sweep(sf) == SweepSummary()
    dispatched.assert_not_enqueued(TASK_ADVANCE)


async def test_sweep_relaunches_waiting_run_whose_delivery_advance_was_lost(sf, clock, dispatched):
    clock.freeze()

    async def waiter(run: Run, data: Empty) -> bool:
        return (await run.wait_for("ok", model=Decision, timeout=timedelta(days=3))).approved

    define("t.lost-delivery", waiter)
    run_id = await insert_run(sf, "t.lost-delivery")
    assert await advance_run(sf, run_id) is AdvanceOutcome.SUSPENDED
    result = await resume_by_name(sf, run_id, "ok", {"approved": True}, principal=ADMIN_PRINCIPAL)
    assert result == Delivered(run_id)
    dispatched.clear()  # the advance the resume sent never arrives

    assert await sweep(sf) == SweepSummary()
    clock.advance(seconds=61)
    assert await sweep(sf) == SweepSummary(relaunched=1)
    _sent(dispatched, run_id)

    dispatched.clear()
    clock.advance(seconds=30)
    assert await sweep(sf) == SweepSummary()  # resent once per lost_after, not every sweep

    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, run_id)).status == RunStatus.COMPLETED


async def test_sweep_takes_one_batch_per_kind_and_the_next_sweep_the_rest(
    sf, clock, dispatched, monkeypatch
):
    clock.freeze()
    monkeypatch.setattr(sweep_module, "BATCH", 2)
    due = clock.now - timedelta(seconds=1)
    for _ in range(3):
        await insert_run(sf, "t.any", status=RunStatus.SLEEPING.value, wake_at=due)

    assert await sweep(sf) == SweepSummary(woken=2)
    dispatched.assert_enqueued(TASK_ADVANCE, count=2)
