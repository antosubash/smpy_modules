"""Operator controls: cancel, retry, replay from a step."""

from __future__ import annotations

from sm_workflows import api
from sm_workflows.contracts import Delivered, NotFound, Run
from sm_workflows.core.constants import TASK_ADVANCE
from sm_workflows.core.status import ErrorCode, RunStatus
from sm_workflows.engine import AdvanceOutcome, advance_run

from tests.api.support import ADMIN_PRINCIPAL, Decision, control, resume, resume_by_name, start
from tests.engine.support import Counter, Empty, define, load, steps


async def test_cancel_expires_tokens(sf, clock, dispatched):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> None:
        await run.wait_for("pay", model=Decision)

    define("t.cancel", flow)
    started = await start(sf, "t.cancel", claims=("pay",))
    assert await advance_run(sf, started.run_id) is AdvanceOutcome.SUSPENDED

    assert await control(sf, api.cancel, started.run_id)
    run = await load(sf, started.run_id)
    assert (run.status, run.error) == (RunStatus.CANCELLED, {"code": ErrorCode.CANCELLED})
    assert run.finished_at == clock.now
    assert await resume(sf, started.tokens["pay"], {"approved": True}) == NotFound()
    assert not await control(sf, api.cancel, started.run_id)
    assert await advance_run(sf, started.run_id) is AdvanceOutcome.NOT_RUNNABLE


async def test_retry_resumes_from_stored_steps(sf, dispatched):
    count = Counter()
    b_calls: list[int] = []

    def flaky() -> str:
        b_calls.append(1)
        if len(b_calls) == 1:
            raise RuntimeError("down")
        return "up"

    async def flow(run: Run, data: Empty) -> str:
        await run.step("a", count("a"))
        return await run.step("b", flaky, retries=1)

    define("t.retry-run", flow)
    run_id = (await start(sf, "t.retry-run")).run_id
    assert await advance_run(sf, run_id) is AdvanceOutcome.FAILED
    assert not await control(sf, api.replay_from, run_id, -1)
    dispatched.clear()

    assert await control(sf, api.retry, run_id)
    dispatched.assert_enqueued(TASK_ADVANCE, args=[run_id], count=1)
    run = await load(sf, run_id)
    assert (run.status, run.error, run.attempts) == (RunStatus.PENDING, None, 0)
    assert [s.name for s in await steps(sf, run_id)] == ["a"]

    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, run_id)).output == "up"
    assert (count.calls, len(b_calls)) == ({"a": 1}, 2)
    assert not await control(sf, api.retry, run_id)  # only a failed run retries


async def test_replay_from_step_reexecutes_tail(sf):
    count = Counter()

    async def flow(run: Run, data: Empty) -> list:
        return [await run.step(n, count(n)) for n in ("a", "b", "c")]

    define("t.replay", flow)
    run_id = (await start(sf, "t.replay")).run_id
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED

    assert await control(sf, api.replay_from, run_id, 1)
    run = await load(sf, run_id)
    assert (run.status, run.output) == (RunStatus.PENDING, None)
    assert [s.name for s in await steps(sf, run_id)] == ["a"]
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert count.calls == {"a": 1, "b": 2, "c": 2}


async def test_replay_from_wait_reopens_its_token(sf, clock):
    clock.freeze()
    raws: list[str] = []

    async def flow(run: Run, data: Empty) -> bool:
        raw = await run.token("ok")
        raws.append(raw)
        return (await run.wait_for("ok", model=Decision)).approved

    define("t.reopen", flow)
    run_id = (await start(sf, "t.reopen")).run_id
    await advance_run(sf, run_id)
    assert await resume(sf, raws[0], {"approved": True}) == Delivered(run_id)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED

    assert await control(sf, api.replay_from, run_id, 1)  # the wait, not the token
    await advance_run(sf, run_id)
    assert (await load(sf, run_id)).status == RunStatus.WAITING
    assert raws[-1] == raws[0]
    assert await resume(sf, raws[0], {"approved": False}) == Delivered(run_id)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, run_id)).output is False


async def test_replay_from_keeps_a_no_deadline_wait_open(sf, clock):
    """An implicit token of a wait with no timeout never expires, replay included."""
    clock.freeze()

    async def flow(run: Run, data: Empty) -> bool:
        return (await run.wait_for("ok", model=Decision)).approved

    define("t.reopen-open", flow)
    run_id = (await start(sf, "t.reopen-open")).run_id
    await advance_run(sf, run_id)
    assert await resume_by_name(
        sf, run_id, "ok", {"approved": True}, principal=ADMIN_PRINCIPAL
    ) == Delivered(run_id)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED

    assert await control(sf, api.replay_from, run_id, 0)
    await advance_run(sf, run_id)
    clock.advance(days=40)
    assert await resume_by_name(
        sf, run_id, "ok", {"approved": False}, principal=ADMIN_PRINCIPAL
    ) == Delivered(run_id)


async def test_replay_refuses_an_unrecorded_step_and_a_cancelled_run(sf, clock, dispatched):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> None:
        await run.wait_for("pay", model=Decision)

    define("t.replay-guard", flow)
    run_id = (await start(sf, "t.replay-guard")).run_id
    assert await advance_run(sf, run_id) is AdvanceOutcome.SUSPENDED
    dispatched.clear()

    assert not await control(sf, api.replay_from, run_id, 1)  # only step 0 is recorded
    assert (await load(sf, run_id)).status == RunStatus.WAITING
    assert [s.name for s in await steps(sf, run_id)] == ["pay"]

    assert await control(sf, api.cancel, run_id)
    assert not await control(sf, api.replay_from, run_id, 0)
    assert (await load(sf, run_id)).status == RunStatus.CANCELLED
    dispatched.assert_enqueued(TASK_ADVANCE, count=0)
