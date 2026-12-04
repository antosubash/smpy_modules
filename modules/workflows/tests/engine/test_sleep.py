"""Durable sleep: the run parks until ``wake_at`` and frees the worker."""

from __future__ import annotations

from datetime import timedelta

from sm_workflows.contracts import Run
from sm_workflows.core.constants import QUEUE, TASK_ADVANCE
from sm_workflows.core.status import RunStatus, StepKind
from sm_workflows.engine import AdvanceOutcome, advance_run
from sm_workflows.engine.dispatch import COUNTDOWN_MAX, countdown_until

from tests.engine.support import Counter, Empty, define, insert_run, load, steps


async def test_sleep_suspends_until_wake_at(sf, clock, dispatched):
    clock.freeze()
    count = Counter()

    async def flow(run: Run, data: Empty) -> str:
        await run.sleep("long", timedelta(hours=2))
        await run.step("after", count("after"))
        return "done"

    define("t.sleep", flow)
    run_id = await insert_run(sf, "t.sleep")

    assert await advance_run(sf, run_id) is AdvanceOutcome.PROGRESSED
    run = await load(sf, run_id)
    assert (run.status, run.wake_at) == (RunStatus.SLEEPING, clock.now + timedelta(hours=2))
    (sleep,) = await steps(sf, run_id)
    assert sleep.kind == StepKind.SLEEP
    # Over an hour: left to the sweep, no countdown message.
    dispatched.assert_not_enqueued(TASK_ADVANCE)

    clock.advance(hours=1)
    assert await advance_run(sf, run_id) is AdvanceOutcome.NOT_RUNNABLE
    assert count.calls == {}

    clock.advance(hours=1)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert count.calls == {"after": 1}
    assert (await load(sf, run_id)).output == "done"


async def test_short_sleep_sends_countdown(sf, clock, dispatched):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> None:
        await run.sleep("short", timedelta(minutes=10))

    define("t.short", flow)
    run_id = await insert_run(sf, "t.short")

    assert await advance_run(sf, run_id) is AdvanceOutcome.PROGRESSED
    (sent,) = dispatched.assert_enqueued(TASK_ADVANCE, args=[run_id])
    assert sent.options["countdown"] == 600
    assert sent.options["queue"] == QUEUE
    assert sent.options["headers"]["sm_tenant_id"] == "default"


async def test_zero_sleep_continues(sf, clock):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> str:
        await run.sleep("none", timedelta(0))
        return "through"

    define("t.zero", flow)
    run_id = await insert_run(sf, "t.zero")
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, run_id)).output == "through"


def test_countdown_limit_is_inclusive(clock):
    now = clock.now
    assert countdown_until(now + COUNTDOWN_MAX, now) == COUNTDOWN_MAX.total_seconds()
    assert countdown_until(now + COUNTDOWN_MAX + timedelta(seconds=1), now) is None
    assert countdown_until(now - timedelta(seconds=5), now) == 0.0
