"""Wait edge cases: a payload the wait rejects, waits with no timeout, claim TTLs."""

from __future__ import annotations

import logging
from datetime import timedelta

from pydantic import create_model
from sm_workflows.contracts import Delivered, NotFound, Run
from sm_workflows.core.status import RunStatus, StepStatus
from sm_workflows.engine import AdvanceOutcome, advance_run
from sm_workflows.engine.waits import MAX_REJECTED_LEN

from tests.api.support import ADMIN_PRINCIPAL, Decision, resume, resume_by_name, start
from tests.engine.support import Empty, define, load, steps

_raws: dict[str, str] = {}


async def _review(run: Run, data: Empty) -> dict:
    raw = await run.token("review")
    await run.step("notify", lambda: _raws.update(review=raw) or "sent")
    decision = await run.wait_for("review", model=Decision, timeout=timedelta(hours=1))
    return {"approved": decision.approved}


async def test_invalid_payload_reopens_the_wait(sf, clock, caplog):
    clock.freeze()
    _raws.clear()
    define("t.reject", _review)
    run_id = (await start(sf, "t.reject")).run_id
    assert await advance_run(sf, run_id) is AdvanceOutcome.PROGRESSED
    raw = _raws["review"]

    assert await resume(sf, raw, {"approved": "not-a-bool", "secret": "s3"}) == Delivered(run_id)
    with caplog.at_level(logging.WARNING):
        assert await advance_run(sf, run_id) is AdvanceOutcome.SUSPENDED
    run = await load(sf, run_id)
    assert (run.status, run.error) == (RunStatus.WAITING, None)
    assert run.wake_at == clock.now + timedelta(hours=1)
    wait = (await steps(sf, run_id))[-1]
    assert wait.status == StepStatus.WAITING
    assert wait.output["deadline"] == (clock.now + timedelta(hours=1)).isoformat()
    assert "approved" in wait.output["rejected"] and len(wait.output["rejected"]) <= 500
    assert "payload" not in wait.output
    assert run_id in caplog.text and "review" in caplog.text
    assert "not-a-bool" not in caplog.text and "s3" not in caplog.text

    # The token is open again: a valid answer completes the wait normally.
    assert await resume(sf, raw, {"approved": True}) == Delivered(run_id)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, run_id)).output == {"approved": True}
    wait = (await steps(sf, run_id))[-1]
    assert (wait.status, wait.output) == (StepStatus.COMPLETED, {"payload": {"approved": True}})
    assert await resume(sf, raw, {"approved": False}) == NotFound()


async def test_invalid_early_claim_payload_waits_for_a_valid_one(sf, clock):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> bool:
        return (await run.wait_for("pay", model=Decision)).approved

    define("t.reject-claim", flow)
    started = await start(sf, "t.reject-claim", claims=("pay",))
    raw = started.tokens["pay"]
    assert await resume(sf, raw, {"approved": []}) != NotFound()
    assert await advance_run(sf, started.run_id) is AdvanceOutcome.SUSPENDED
    run = await load(sf, started.run_id)
    assert (run.status, run.wake_at) == (RunStatus.WAITING, None)
    wait = (await steps(sf, started.run_id))[-1]
    assert wait.status == StepStatus.WAITING
    assert wait.output["deadline"] is None and wait.output["rejected"]

    assert await resume(sf, raw, {"approved": True}) == Delivered(started.run_id)
    assert await advance_run(sf, started.run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, started.run_id)).output is True


async def test_wait_without_timeout_never_expires(sf, clock):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> bool:
        return (await run.wait_for("review", model=Decision)).approved

    define("t.forever", flow)
    run_id = (await start(sf, "t.forever")).run_id
    assert await advance_run(sf, run_id) is AdvanceOutcome.SUSPENDED

    clock.advance(days=40)
    result = await resume_by_name(
        sf, run_id, "review", {"approved": True}, principal=ADMIN_PRINCIPAL
    )
    assert result == Delivered(run_id)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, run_id)).output is True


async def test_run_token_ttl_tightens_a_claim(sf, clock):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> bool:
        await run.token("pay", ttl=timedelta(hours=1))
        return (await run.wait_for("pay", model=Decision)).approved

    define("t.tight", flow)
    started = await start(sf, "t.tight", claims=("pay",))
    assert await advance_run(sf, started.run_id) is AdvanceOutcome.PROGRESSED

    clock.advance(hours=2)  # inside the claim's default 3 days, past run.token's hour
    assert await resume(sf, started.tokens["pay"], {"approved": True}) == NotFound()


async def test_rejection_summary_is_capped(sf, clock):
    clock.freeze()
    wide = create_model("Wide", **{f"field_{i:03d}": (int, ...) for i in range(60)})

    async def flow(run: Run, data: Empty) -> None:
        await run.wait_for("wide", model=wide)

    define("t.wide", flow)
    started = await start(sf, "t.wide", claims=("wide",))
    assert await resume(sf, started.tokens["wide"], {}) != NotFound()
    assert await advance_run(sf, started.run_id) is AdvanceOutcome.SUSPENDED
    wait = (await steps(sf, started.run_id))[-1]
    assert len(wait.output["rejected"]) == MAX_REJECTED_LEN
