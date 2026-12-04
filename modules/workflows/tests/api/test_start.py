"""``start_workflow``: joins the caller's transaction, idempotent on a key."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError
from simple_module_core.runtime.correlation import correlation_id
from sm_workflows import api
from sm_workflows.contracts import Run, WorkflowError, start_workflow
from sm_workflows.core.constants import QUEUE, TASK_ADVANCE
from sm_workflows.core.status import RunStatus
from sm_workflows.core.tenancy import TenantUnbound
from sm_workflows.engine import tokens
from sm_workflows.models import WorkflowRun, WorkflowToken
from sqlalchemy import select

from tests.api.support import start
from tests.engine.support import define, load


class Order(BaseModel):
    order_id: str
    amount: int = 0


async def _flow(run: Run, data: Order) -> str:
    return data.order_id


async def test_start_inserts_pending_and_enqueues_after_commit(sf, dispatched):
    define("t.start", _flow)
    token = correlation_id.set("corr-7")
    try:
        async with sf() as db:
            started = await start_workflow(
                db, "t.start", {"order_id": "o-1"}, initiator_user_id="u-9"
            )
            dispatched.assert_not_enqueued(TASK_ADVANCE)  # nothing before the commit
            await db.commit()
    finally:
        correlation_id.reset(token)

    assert started.created and started.tokens == {}
    (sent,) = dispatched.assert_enqueued(TASK_ADVANCE, args=[started.run_id])
    assert sent.options["queue"] == QUEUE
    assert sent.options["headers"]["sm_tenant_id"] == "default"
    run = await load(sf, started.run_id)
    assert (run.status, run.version, run.tenant_id) == (RunStatus.PENDING, 1, "default")
    assert run.input == {"order_id": "o-1", "amount": 0}
    assert (run.initiator_user_id, run.correlation_id) == ("u-9", "corr-7")


async def test_start_does_not_commit(sf, dispatched):
    define("t.start", _flow)
    async with sf() as db:
        await api.start_workflow(db, "t.start", Order(order_id="o-1"), claims=("pay",))
        await db.rollback()
    async with sf() as db:
        assert (await db.execute(select(WorkflowRun))).first() is None
        assert (await db.execute(select(WorkflowToken))).first() is None
    dispatched.assert_not_enqueued(TASK_ADVANCE)


async def test_start_idempotent_key(sf):
    define("t.start", _flow)
    first = await start(sf, "t.start", {"order_id": "o-1"}, key="order:o-1")
    again = await start(sf, "t.start", {"order_id": "o-1"}, key="order:o-1", claims=("x",))
    assert first.created and not again.created
    assert again.run_id == first.run_id and again.tokens == {}
    other = await start(sf, "t.start", {"order_id": "o-2"}, key="order:o-2")
    assert other.run_id != first.run_id

    async with sf() as db:
        assert await api.cancel(db, first.run_id)
        await db.commit()
    fresh = await start(sf, "t.start", {"order_id": "o-1"}, key="order:o-1")
    assert fresh.created and fresh.run_id != first.run_id


async def test_start_claims_return_tokens(sf):
    define("t.start", _flow)
    started = await start(sf, "t.start", {"order_id": "o-1"}, claims=("pay", "ship"))
    assert set(started.tokens) == {"pay", "ship"}
    async with sf() as db:
        rows = (await db.execute(select(WorkflowToken))).scalars().all()
    assert {r.token_hash for r in rows} == {tokens.hash_token(t) for t in started.tokens.values()}
    assert all(r.user_id is None and r.role is None for r in rows)


async def test_start_rejects_unknown_and_invalid(sf):
    define("t.start", _flow)
    async with sf() as db:
        with pytest.raises(WorkflowError):
            await api.start_workflow(db, "t.nope", {})
        with pytest.raises(ValidationError):
            await api.start_workflow(db, "t.start", {"amount": 3})


@pytest.mark.unbound_tenant
async def test_start_needs_a_tenant(sf):
    define("t.start", _flow)
    async with sf() as db:
        with pytest.raises(TenantUnbound):
            await api.start_workflow(db, "t.start", {"order_id": "o-1"})
