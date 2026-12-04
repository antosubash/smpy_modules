"""Step retries with exponential backoff, and the dead letter."""

from __future__ import annotations

from datetime import timedelta

from sm_workflows.contracts import Run
from sm_workflows.core.constants import TASK_ADVANCE
from sm_workflows.core.status import ErrorCode, RunStatus, StepStatus
from sm_workflows.engine import AdvanceOutcome, advance_run

from tests.engine.support import Empty, define, insert_run, load, steps


def _flaky(failures: int):
    calls: list[int] = []

    def fn() -> dict:
        calls.append(1)
        if len(calls) <= failures:
            raise RuntimeError(f"boom {len(calls)}")
        return {"ok": True}

    return fn, calls


async def test_step_retry_then_success(sf, clock, dispatched):
    clock.freeze()
    fn, calls = _flaky(1)

    async def flow(run: Run, data: Empty) -> dict:
        return await run.step("flaky", fn)

    define("t.retry", flow)
    run_id = await insert_run(sf, "t.retry")

    assert await advance_run(sf, run_id) is AdvanceOutcome.SUSPENDED
    run = await load(sf, run_id)
    assert run.status == RunStatus.SLEEPING
    assert run.wake_at == clock.now + timedelta(seconds=30)
    (sent,) = dispatched.assert_enqueued(TASK_ADVANCE, args=[run_id])
    assert sent.options["countdown"] == 30

    assert await advance_run(sf, run_id) is AdvanceOutcome.NOT_RUNNABLE
    clock.advance(seconds=30)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert len(calls) == 2
    (step,) = await steps(sf, run_id)
    assert (step.status, step.attempts, step.output) == (StepStatus.COMPLETED, 2, {"ok": True})
    assert (await load(sf, run_id)).output == {"ok": True}


async def test_step_retries_exhausted_fails_run(sf, clock):
    clock.freeze()
    fn, calls = _flaky(99)

    async def flow(run: Run, data: Empty) -> dict:
        return await run.step("flaky", fn)

    define("t.dead", flow)
    run_id = await insert_run(sf, "t.dead")

    assert await advance_run(sf, run_id) is AdvanceOutcome.SUSPENDED
    assert (await load(sf, run_id)).wake_at == clock.now + timedelta(seconds=30)
    clock.advance(seconds=30)
    assert await advance_run(sf, run_id) is AdvanceOutcome.SUSPENDED
    assert (await load(sf, run_id)).wake_at == clock.now + timedelta(seconds=60)
    clock.advance(seconds=60)
    assert await advance_run(sf, run_id) is AdvanceOutcome.FAILED

    assert len(calls) == 3
    run = await load(sf, run_id)
    assert run.status == RunStatus.FAILED
    assert run.error == {
        "code": ErrorCode.STEP_FAILED,
        "step": "flaky",
        "message": "RuntimeError: boom 3",
    }
    (step,) = await steps(sf, run_id)
    assert (step.status, step.attempts) == (StepStatus.FAILED, 3)
    assert step.error == "RuntimeError: boom 3"


async def test_unserializable_step_output_fails_run(sf, clock):
    clock.freeze()
    calls: list[int] = []

    def opaque() -> object:
        calls.append(1)
        return object()

    async def flow(run: Run, data: Empty) -> None:
        await run.step("opaque", opaque)

    define("t.opaque", flow)
    run_id = await insert_run(sf, "t.opaque")

    assert await advance_run(sf, run_id) is AdvanceOutcome.FAILED
    run = await load(sf, run_id)
    assert run.error["code"] == ErrorCode.STEP_FAILED
    assert run.error["step"] == "opaque"
    assert "unserializable" in run.error["message"]
    (step,) = await steps(sf, run_id)
    assert step.status == StepStatus.FAILED
    # Dead-lettered at once (no retries of a deterministic failure), never re-run.
    clock.advance(hours=1)
    assert await advance_run(sf, run_id) is AdvanceOutcome.NOT_RUNNABLE
    assert calls == [1]


async def test_async_step_and_workflow_exception(sf, clock):
    clock.freeze()

    async def fetch() -> list[int]:
        return [1, 2]

    async def flow(run: Run, data: Empty) -> None:
        await run.step("fetch", fetch)
        raise ValueError("bad input")

    define("t.raise", flow)
    run_id = await insert_run(sf, "t.raise")

    assert await advance_run(sf, run_id) is AdvanceOutcome.FAILED
    run = await load(sf, run_id)
    assert run.error == {
        "code": ErrorCode.STEP_FAILED,
        "step": None,
        "message": "ValueError: bad input",
    }
    assert [s.output for s in await steps(sf, run_id)] == [[1, 2]]
