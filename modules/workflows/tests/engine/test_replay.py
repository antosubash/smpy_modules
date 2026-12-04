"""Replay from the top: recorded steps return their stored output."""

from __future__ import annotations

from datetime import timedelta

from simple_module_db import current_tenant_id, tenant_context
from sm_workflows.contracts import Run, _reset_registry
from sm_workflows.core.status import ErrorCode, RunStatus
from sm_workflows.engine import AdvanceOutcome, advance_run

from tests.engine.support import Counter, Empty, define, insert_run, load, steps


async def test_steps_execute_once_across_replays(sf, clock):
    clock.freeze()
    count = Counter()

    async def flow(run: Run, data: Empty) -> dict:
        a = await run.step("a", count("a"))
        await run.sleep("nap", timedelta(minutes=5))
        b = await run.step("b", count("b"))
        await run.sleep("nap-2", timedelta(minutes=5))
        return {"a": a, "b": b}

    define("t.once", flow)
    run_id = await insert_run(sf, "t.once")

    assert await advance_run(sf, run_id) is AdvanceOutcome.PROGRESSED
    clock.advance(minutes=6)
    assert await advance_run(sf, run_id) is AdvanceOutcome.PROGRESSED
    clock.advance(minutes=6)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED

    assert count.calls == {"a": 1, "b": 1}
    assert [s.name for s in await steps(sf, run_id)] == ["a", "nap", "b", "nap-2"]


async def test_completed_run_output_stored(sf, clock):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> dict:
        value = await run.step("load", lambda: {"n": 41})
        return {"answer": value["n"] + 1, "at": run.now()}

    define("t.output", flow)
    run_id = await insert_run(sf, "t.output", correlation_id="corr-1")

    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    run = await load(sf, run_id)
    assert run.status == RunStatus.COMPLETED
    assert run.output == {"answer": 42, "at": clock.now.isoformat().replace("+00:00", "Z")}
    assert run.finished_at == clock.now
    assert run.error is None
    assert run.attempts == 0
    assert await advance_run(sf, run_id) is AdvanceOutcome.NOT_RUNNABLE


async def test_replay_mismatch_fails_cleanly(sf, clock):
    clock.freeze()

    async def v1(run: Run, data: Empty) -> None:
        await run.step("a", lambda: 1)
        await run.sleep("nap", timedelta(minutes=5))

    define("t.rename", v1)
    run_id = await insert_run(sf, "t.rename")
    assert await advance_run(sf, run_id) is AdvanceOutcome.PROGRESSED

    _reset_registry()

    async def renamed(run: Run, data: Empty) -> None:
        await run.step("a-renamed", lambda: 1)
        await run.sleep("nap", timedelta(minutes=5))

    define("t.rename", renamed)
    clock.advance(minutes=6)

    assert await advance_run(sf, run_id) is AdvanceOutcome.FAILED
    run = await load(sf, run_id)
    assert run.status == RunStatus.FAILED
    assert run.error["code"] == ErrorCode.REPLAY_MISMATCH
    assert "'a-renamed'" in run.error["message"]
    assert [s.name for s in await steps(sf, run_id)] == ["a", "nap"]
    assert await advance_run(sf, run_id) is AdvanceOutcome.NOT_RUNNABLE


async def test_runs_under_run_tenant(sf):
    seen: list[str | None] = []

    async def flow(run: Run, data: Empty) -> str:
        await run.step("who", lambda: seen.append(current_tenant_id.get()) or "ok")
        return run.tenant_id

    define("t.tenant", flow)
    with tenant_context("acme"):
        run_id = await insert_run(sf, "t.tenant")

    # The ambient tenant is ``default``; the run is ``acme``'s.
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert seen == ["acme"]
    assert current_tenant_id.get() == "default"
    with tenant_context("acme"):
        run = await load(sf, run_id)
    assert (run.tenant_id, run.output) == ("acme", "acme")


async def test_missing_run(sf):
    assert await advance_run(sf, "0" * 32) is AdvanceOutcome.MISSING
