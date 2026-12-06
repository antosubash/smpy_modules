"""A run finishes on the version it started under, or dead-letters."""

from __future__ import annotations

from sm_workflows.contracts import Run
from sm_workflows.core.status import ErrorCode, RunStatus
from sm_workflows.engine import AdvanceOutcome, advance_run

from tests.engine.support import Empty, define, insert_run, load


async def _old(run: Run, data: Empty) -> str:
    return await run.step("old", lambda: "v1")


async def _new(run: Run, data: Empty) -> str:
    return await run.step("new", lambda: "v2")


async def test_version_mismatch_and_previous_versions(sf):
    define("t.versioned", _new, version=2)
    stranded = await insert_run(sf, "t.versioned", version=1)
    assert await advance_run(sf, stranded) is AdvanceOutcome.FAILED
    run = await load(sf, stranded)
    assert run.error["code"] == ErrorCode.VERSION_MISMATCH

    from sm_workflows.contracts import _reset_registry

    _reset_registry()
    define("t.versioned", _new, version=2, previous={1: _old})
    old_run = await insert_run(sf, "t.versioned", version=1)
    new_run = await insert_run(sf, "t.versioned", version=2)
    assert await advance_run(sf, old_run) is AdvanceOutcome.COMPLETED
    assert await advance_run(sf, new_run) is AdvanceOutcome.COMPLETED
    assert (await load(sf, old_run)).output == "v1"
    assert (await load(sf, new_run)).output == "v2"


async def test_definition_missing(sf):
    run_id = await insert_run(sf, "t.gone")
    assert await advance_run(sf, run_id) is AdvanceOutcome.FAILED
    run = await load(sf, run_id)
    assert run.status == RunStatus.FAILED
    assert run.error["code"] == ErrorCode.DEFINITION_MISSING
    assert await advance_run(sf, run_id) is AdvanceOutcome.NOT_RUNNABLE
