"""One advance at a time: the lease admits one, the fence refuses a stale one."""

from __future__ import annotations

import asyncio

from sm_workflows.contracts import Run
from sm_workflows.core.status import RunStatus
from sm_workflows.engine import AdvanceOutcome, advance_run

from tests.engine.support import Counter, Empty, bump_fence, define, insert_run, load, steps


async def test_stale_fence_write_rejected(sf):
    async def flow(run: Run, data: Empty) -> None:
        async def overtaken() -> str:
            await bump_fence(sf, run.id)  # a newer advance took the run meanwhile
            return "late"

        await run.step("slow", overtaken)

    define("t.stale", flow)
    run_id = await insert_run(sf, "t.stale")

    assert await advance_run(sf, run_id) is AdvanceOutcome.BUSY
    assert await steps(sf, run_id) == []
    run = await load(sf, run_id)
    assert run.status == RunStatus.RUNNING  # left for the owner (or the sweep)
    assert run.output is None


async def test_concurrent_advance_single_progress(file_db_state):
    sf = file_db_state.session_factory
    count = Counter()
    release = asyncio.Event()

    async def flow(run: Run, data: Empty) -> str:
        async def hold() -> str:
            await release.wait()  # held until the other advance has given up
            return "once"

        await run.step("hold", hold)
        await run.step("count", count("count"))
        return "done"

    define("t.race", flow)
    run_id = await insert_run(sf, "t.race")

    async def advance() -> AdvanceOutcome:
        try:
            return await advance_run(sf, run_id)
        finally:
            release.set()

    results = await asyncio.gather(advance(), advance())
    assert sorted(results) == sorted([AdvanceOutcome.BUSY, AdvanceOutcome.COMPLETED])
    assert count.calls == {"count": 1}
    assert [s.name for s in await steps(sf, run_id)] == ["hold", "count"]
    run = await load(sf, run_id)
    assert (run.status, run.output) == (RunStatus.COMPLETED, "done")


async def test_redelivered_advance_after_completion_is_noop(sf):
    count = Counter()

    async def flow(run: Run, data: Empty) -> None:
        await run.step("once", count("once"))

    define("t.redeliver", flow)
    run_id = await insert_run(sf, "t.redeliver")
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert await advance_run(sf, run_id) is AdvanceOutcome.NOT_RUNNABLE
    assert count.calls == {"once": 1}
