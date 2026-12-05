"""Security regressions: tenant isolation of operator calls, actor binding of claims."""

from __future__ import annotations

from datetime import timedelta

from simple_module_db import tenant_context
from sm_workflows import api
from sm_workflows.contracts import Delivered, NotFound, Run
from sm_workflows.core.status import ErrorCode, RunStatus
from sm_workflows.engine import AdvanceOutcome, advance_run, tokens
from sm_workflows.models import WorkflowToken
from sqlalchemy import update
from sqlmodel import col

from tests.api.support import (
    ADMIN_PRINCIPAL,
    VIEWER_PRINCIPAL,
    Decision,
    control,
    resume,
    resume_by_name,
    start,
)
from tests.engine.support import Empty, bump_fence, define, load


async def test_operator_calls_never_reach_another_tenants_run(sf, clock, dispatched):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> None:
        await run.wait_for("pay", model=Decision)

    define("t.iso", flow)
    run_id = (await start(sf, "t.iso")).run_id
    assert await advance_run(sf, run_id) is AdvanceOutcome.SUSPENDED

    with tenant_context("other"):
        assert not await control(sf, api.cancel, run_id)
        assert not await control(sf, api.replay_from, run_id, 0)
        assert not await control(sf, api.retry, run_id)
        assert await resume_by_name(
            sf, run_id, "pay", {"approved": True}, principal=ADMIN_PRINCIPAL
        ) == (NotFound())

    assert (await load(sf, run_id)).status == RunStatus.WAITING


async def test_start_key_is_per_tenant(sf, dispatched):
    async def flow(run: Run, data: Empty) -> None:
        await run.sleep("nap", timedelta(days=1))

    define("t.keyed", flow)
    first = await start(sf, "t.keyed", key="k1")
    with tenant_context("other"):
        second = await start(sf, "t.keyed", key="k1")
    assert second.created and second.run_id != first.run_id


async def test_token_binding_applies_to_an_unbound_claim(sf, clock, dispatched):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> bool:
        await run.token("approval", role="admin")
        return (await run.wait_for("approval", model=Decision)).approved

    define("t.claim-bind", flow)
    started = await start(sf, "t.claim-bind", claims=("approval",))
    await advance_run(sf, started.run_id)

    raw = started.tokens["approval"]
    assert await resume(sf, raw, {"approved": True}) == NotFound()
    assert await resume(sf, raw, {"approved": True}, principal=VIEWER_PRINCIPAL) == NotFound()
    assert await resume(sf, raw, {"approved": True}, principal=ADMIN_PRINCIPAL) != NotFound()


async def test_token_binding_conflicting_with_claim_fails_run(sf, clock, dispatched):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> None:
        await run.token("approval", role="admin")

    define("t.claim-conflict", flow)
    started = await start(sf, "t.claim-conflict", claims=("approval",))
    async with sf() as db:  # the claim already carries a different binding
        await db.execute(
            update(WorkflowToken)
            .where(col(WorkflowToken.run_id) == started.run_id)
            .values(user_id="someone-else")
        )
        await db.commit()
    assert await advance_run(sf, started.run_id) is AdvanceOutcome.FAILED
    assert (await load(sf, started.run_id)).error["code"] == ErrorCode.STEP_FAILED


async def test_resume_by_name_requires_a_principal(sf, clock, dispatched):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> None:
        await run.wait_for("ok", model=Decision)

    define("t.byname", flow)
    run_id = (await start(sf, "t.byname")).run_id
    await advance_run(sf, run_id)
    assert await resume_by_name(sf, run_id, "ok", {"approved": True}, principal=None) == (
        NotFound()
    )


async def test_resume_by_name_can_refuse_an_unbound_wait(sf, clock, dispatched):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> None:
        await run.wait_for("ok", model=Decision)

    define("t.unbound", flow)
    run_id = (await start(sf, "t.unbound")).run_id
    await advance_run(sf, run_id)
    refused = await resume_by_name(
        sf, run_id, "ok", {"approved": True}, principal=ADMIN_PRINCIPAL, allow_unbound=False
    )
    assert refused == NotFound()
    async with sf() as db:
        row = await tokens.get_token(db, run_id, "ok")
    assert row is not None and row.consumed_at is None
    allowed = await resume_by_name(sf, run_id, "ok", {"approved": True}, principal=ADMIN_PRINCIPAL)
    assert allowed == Delivered(run_id=run_id)


async def test_consume_refuses_a_claim_bound_after_the_actor_check(sf, clock, dispatched):
    """The TOCTOU window: resume checked an unbound claim, run.token bound it."""
    clock.freeze()

    async def flow(run: Run, data: Empty) -> None:
        await run.wait_for("approval", model=Decision)

    define("t.toctou", flow)
    started = await start(sf, "t.toctou", claims=("approval",))
    async with sf() as db:
        seen = await tokens.get_token(db, started.run_id, "approval")
        assert seen is not None and seen.role is None
        assert await tokens.bind(db, seen.id, user_id=None, role="admin")
        assert not await tokens.consume(db, seen, {"approved": True})
        await db.commit()


async def test_stale_advance_cannot_bind_a_claim(sf, clock, dispatched):
    """Binding a claim is a fenced write: an advance that lost the run leaves it unbound."""
    clock.freeze()

    async def flow(run: Run, data: Empty) -> None:
        await bump_fence(sf, run.id)  # a newer advance took the run meanwhile
        await run.token("approval", role="admin")

    define("t.claim-stale", flow)
    started = await start(sf, "t.claim-stale", claims=("approval",))

    assert await advance_run(sf, started.run_id) is AdvanceOutcome.BUSY
    async with sf() as db:
        row = await tokens.get_token(db, started.run_id, "approval")
    assert row is not None and (row.user_id, row.role) == (None, None)
