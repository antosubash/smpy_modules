"""``resume``: single use, actor- and tenant-bound, and racing the timeout."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from simple_module_db import tenant_context
from sm_workflows.contracts import Delivered, NotFound, Pending, Run, WaitTimeout
from sm_workflows.core.constants import TASK_ADVANCE
from sm_workflows.core.status import RunStatus, StepKind, StepStatus
from sm_workflows.engine import AdvanceOutcome, advance_run

from tests.api.support import (
    ADMIN_PRINCIPAL,
    VIEWER_PRINCIPAL,
    Decision,
    resume,
    resume_by_name,
    start,
)
from tests.engine.support import Empty, define, load, steps

_raws: dict[str, str] = {}


async def _approval(run: Run, data: Empty) -> dict:
    raw = await run.token("approve", role="admin")
    mine = await run.token("mine", ttl=timedelta(hours=1), user_id="u-1")
    await run.step("notify", lambda: _raws.update(approve=raw, mine=mine) or "sent")
    try:
        decision = await run.wait_for("approve", model=Decision, timeout=timedelta(hours=1))
    except WaitTimeout:
        return {"status": "expired"}
    return {"approved": decision.approved}


async def _waiting_run(sf) -> str:
    _raws.clear()
    define("t.approval", _approval)
    run_id = (await start(sf, "t.approval")).run_id
    assert await advance_run(sf, run_id) is AdvanceOutcome.PROGRESSED
    assert (await load(sf, run_id)).status == RunStatus.WAITING
    return run_id


async def test_wait_then_resume_delivers(sf, clock, dispatched):
    clock.freeze()
    run_id = await _waiting_run(sf)
    assert await advance_run(sf, run_id) is AdvanceOutcome.NOT_RUNNABLE
    dispatched.clear()

    assert await resume(
        sf, _raws["approve"], {"approved": True}, principal=ADMIN_PRINCIPAL
    ) == Delivered(run_id)
    dispatched.assert_enqueued(TASK_ADVANCE, args=[run_id], count=1)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, run_id)).output == {"approved": True}
    wait = (await steps(sf, run_id))[-1]
    assert (wait.name, wait.kind, wait.status) == ("approve", StepKind.WAIT, StepStatus.COMPLETED)
    assert wait.output == {"payload": {"approved": True}}


async def test_resume_race_single_use(file_db_state, clock):
    clock.freeze()
    sf = file_db_state.session_factory
    run_id = await _waiting_run(sf)
    raw = _raws["approve"]

    results = await asyncio.gather(
        resume(sf, raw, {"approved": True}, principal=ADMIN_PRINCIPAL),
        resume(sf, raw, {"approved": False}, principal=ADMIN_PRINCIPAL),
    )
    winners = [r for r in results if not isinstance(r, NotFound)]
    assert len(winners) == 1 and winners[0] == Delivered(run_id)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED


async def test_early_claim_pending_then_consumed(sf, clock, dispatched):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> dict:
        await run.step("charge", lambda: "charged")
        paid = await run.wait_for("pay", model=Decision)
        return {"paid": paid.approved}

    define("t.claim", flow)
    started = await start(sf, "t.claim", claims=("pay",))
    dispatched.clear()

    assert await resume(sf, started.tokens["pay"], {"approved": True}) == Pending(started.run_id)
    dispatched.assert_not_enqueued(TASK_ADVANCE)
    assert await advance_run(sf, started.run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, started.run_id)).output == {"paid": True}


async def test_wait_timeout_raises(sf, clock):
    clock.freeze()
    run_id = await _waiting_run(sf)
    assert (await load(sf, run_id)).wake_at == clock.now + timedelta(hours=1)

    clock.advance(hours=2)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, run_id)).output == {"status": "expired"}
    assert (await steps(sf, run_id))[-1].output == {"timeout": True}
    # The timeout closed the token: a late payload is never also delivered.
    assert (
        await resume(sf, _raws["approve"], {"approved": True}, principal=ADMIN_PRINCIPAL)
        == NotFound()
    )


async def test_resume_before_timeout_advance_wins(sf, clock):
    clock.freeze()
    run_id = await _waiting_run(sf)
    clock.advance(hours=2)  # the wait's timeout has passed; the sweep has not run yet

    assert await resume(
        sf, _raws["approve"], {"approved": True}, principal=ADMIN_PRINCIPAL
    ) == Delivered(run_id)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, run_id)).output == {"approved": True}


async def test_resume_wrong_tenant_wrong_actor_expired_consumed_all_notfound(sf, clock):
    clock.freeze()
    run_id = await _waiting_run(sf)
    approve, mine = _raws["approve"], _raws["mine"]

    assert await resume(sf, "not-a-token", {"approved": True}) == NotFound()
    assert await resume(sf, approve, {"approved": True}) == NotFound()  # no principal
    assert await resume(sf, approve, {"approved": True}, principal=VIEWER_PRINCIPAL) == NotFound()
    assert await resume(sf, mine, {"approved": True}, principal=ADMIN_PRINCIPAL) == NotFound()
    with tenant_context("other"):
        assert (
            await resume(sf, approve, {"approved": True}, principal=ADMIN_PRINCIPAL) == NotFound()
        )
        assert (
            await resume_by_name(
                sf, run_id, "approve", {"approved": True}, principal=ADMIN_PRINCIPAL
            )
            == NotFound()
        )

    assert await resume(sf, approve, {"approved": True}, principal=ADMIN_PRINCIPAL) == Delivered(
        run_id
    )
    assert await resume(sf, approve, {"approved": False}, principal=ADMIN_PRINCIPAL) == NotFound()

    clock.advance(hours=2)  # ``mine`` had a one-hour TTL
    owner = type(ADMIN_PRINCIPAL)(id="u-1", roles=[])
    assert await resume(sf, mine, {"approved": True}, principal=owner) == NotFound()


async def test_resume_by_name_reaches_implicit_token(sf, clock):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> bool:
        return (await run.wait_for("review", model=Decision)).approved

    define("t.byname", flow)
    run_id = (await start(sf, "t.byname")).run_id
    assert await advance_run(sf, run_id) is AdvanceOutcome.SUSPENDED
    assert (await load(sf, run_id)).wake_at is None

    result = await resume_by_name(
        sf, run_id, "review", {"approved": True}, principal=VIEWER_PRINCIPAL
    )
    assert result == Delivered(run_id)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, run_id)).output is True
