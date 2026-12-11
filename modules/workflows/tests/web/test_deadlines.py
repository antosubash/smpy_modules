"""Effective deadline alignment across token steps, approval page and inbox rows."""

from __future__ import annotations

from datetime import timedelta

from sm_workflows.contracts import Run
from sm_workflows.engine import advance_run
from sm_workflows.web.approve import approve_props
from sm_workflows.web.inbox import inbox_props

from tests.api.support import Decision, start
from tests.engine.support import Empty, define, load, steps
from tests.web.support import principal as support_principal


async def _approve(sf, raw: str) -> dict:
    async with sf() as db:
        return await approve_props(
            db, "default", raw, support_principal("admin-1", roles=("admin",))
        )


async def test_expiry_aligns_across_token_step_and_approve_page(sf, clock):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> dict:
        await run.sleep("nap", timedelta(hours=1))
        await run.token("gate", ttl=timedelta(days=3), role="admin")
        decision = await run.wait_for("gate", model=Decision, timeout=timedelta(days=3))
        return {"approved": decision.approved}

    define("t.aligned", flow)
    started = await start(sf, "t.aligned", claims=["gate"])
    await advance_run(sf, started.run_id)
    clock.advance(hours=2)
    await advance_run(sf, started.run_id)

    token_step = next(s for s in await steps(sf, started.run_id) if s.name == "token:gate")
    props = await _approve(sf, started.tokens["gate"])
    assert props["valid"] is True and props["ready"] is True
    assert props["wait"]["expires_at"] == token_step.output["expires_at"]


async def test_shorter_wait_timeout_is_shown_as_page_expiry(sf, clock):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> dict:
        await run.token("gate", ttl=timedelta(days=7), role="admin")
        decision = await run.wait_for("gate", model=Decision, timeout=timedelta(hours=2))
        return {"approved": decision.approved}

    define("t.shorter_wait", flow)
    started = await start(sf, "t.shorter_wait", claims=["gate"])
    await advance_run(sf, started.run_id)

    run = await load(sf, started.run_id)
    props = await _approve(sf, started.tokens["gate"])
    assert props["valid"] is True and props["ready"] is True
    assert run.wake_at is not None
    assert props["wait"]["expires_at"] == run.wake_at.isoformat()


async def test_inbox_applies_wake_at_only_to_the_parked_wait(sf, clock):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> dict:
        await run.token("first", ttl=timedelta(days=7), role="admin")
        await run.token("second", ttl=timedelta(days=7), role="admin")
        a = await run.wait_for("first", model=Decision, timeout=timedelta(hours=2))
        b = await run.wait_for("second", model=Decision, timeout=timedelta(days=7))
        return {"a": a.approved, "b": b.approved}

    define("t.two_tokens", flow)
    started = await start(sf, "t.two_tokens")
    await advance_run(sf, started.run_id)

    run = await load(sf, started.run_id)
    assert run.wake_at is not None
    async with sf() as db:
        data = await inbox_props(db, "default", support_principal("admin-1", roles=("admin",)), 1)
    by_wait = {item["wait"]: item["expires_at"] for item in data["items"]}
    assert by_wait["first"] == run.wake_at.isoformat()
    assert by_wait["second"] == (clock.now + timedelta(days=7)).isoformat()
