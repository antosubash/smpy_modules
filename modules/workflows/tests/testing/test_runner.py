"""``WorkflowTestRunner`` and the ``fake_workflows`` / ``workflow_runner`` fixtures."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from pydantic import BaseModel
from sm_workflows.contracts import Delivered, Run, start_workflow
from sm_workflows.core.constants import TASK_ADVANCE
from sm_workflows.core.status import RunStatus, StepKind
from sm_workflows.engine import dispatch
from sm_workflows.testing import FakeWorkflows, RunNotIdle, WorkflowTestRunner

from tests.api.support import ADMIN_PRINCIPAL, Decision
from tests.engine.support import Counter, Empty, define

_raws: dict[str, str] = {}


class Order(BaseModel):
    order_id: str


@pytest.fixture
def no_real_sleeps(monkeypatch):
    real = asyncio.sleep

    async def guarded(delay: float, *args, **kwargs):
        assert delay <= 0, f"a real sleep of {delay}s"
        return await real(0, *args, **kwargs)

    monkeypatch.setattr(asyncio, "sleep", guarded)


def _define_approval(count: Counter) -> None:
    async def flow(run: Run, data: Order) -> dict:
        await run.step("prepare", count("prepare"))
        await run.sleep("cool-off", timedelta(days=3))
        raw = await run.token("approve", role="admin")
        await run.step("notify", lambda: _raws.update(approve=raw) or "sent")
        decision = await run.wait_for("approve", model=Decision, timeout=timedelta(days=7))
        await run.step("finish", count("finish"))
        return {"order": data.order_id, "approved": decision.approved}

    define("t.order", flow)


async def test_three_day_sleep_and_wait_finish_without_real_sleeps(
    sf, clock, dispatched, no_real_sleeps
):
    clock.freeze()
    count = Counter()
    _define_approval(count)
    async with WorkflowTestRunner(sf, clock) as runner:
        run_id = await runner.start("t.order", Order(order_id="o-1"))
        assert await runner.run_until_idle() is RunStatus.SLEEPING
        assert await runner.advance(days=1) is RunStatus.SLEEPING
        assert await runner.advance(days=2) is RunStatus.WAITING

        assert await runner.resume(
            _raws["approve"], {"approved": True}, principal=ADMIN_PRINCIPAL
        ) == (Delivered(run_id))
        assert await runner.run_until_idle() is RunStatus.COMPLETED

        assert (await runner.get()).output == {"order": "o-1", "approved": True}
        kinds = [(s.name, s.kind) for s in await runner.steps(run_id)]
        assert kinds == [
            ("prepare", StepKind.STEP),
            ("cool-off", StepKind.SLEEP),
            ("token:approve", StepKind.TOKEN),
            ("notify", StepKind.STEP),
            ("approve", StepKind.WAIT),
            ("finish", StepKind.STEP),
        ]
        assert count.calls == {"prepare": 1, "finish": 1}
    # Nothing went to Celery, and closing hands dispatch back to it.
    dispatched.assert_not_enqueued(TASK_ADVANCE)
    assert dispatch._local is None


async def test_wait_timeout_through_advance(sf, clock, dispatched):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> str:
        await run.token("approve")
        await run.wait_for("approve", model=Decision, timeout=timedelta(hours=2))
        return "never"

    define("t.timeout", flow)
    async with WorkflowTestRunner(sf, clock) as runner:
        await runner.start("t.timeout")
        assert await runner.run_until_idle() is RunStatus.WAITING
        assert await runner.advance(hours=2) is RunStatus.FAILED


async def test_run_until_idle_gives_up_after_max_rounds(sf, clock):
    clock.freeze()

    def boom() -> None:
        raise RuntimeError("flaky")

    async def flow(run: Run, data: Empty) -> None:
        # Every failed attempt parks with a zero backoff: a new round each time.
        await run.step("flaky", boom, retries=10, backoff=timedelta(0))

    define("t.ticks", flow)
    with pytest.raises(RunNotIdle):
        async with WorkflowTestRunner(sf, clock) as runner:
            await runner.start("t.ticks")
            await runner.run_until_idle(max_rounds=2)


async def test_workflow_runner_fixture_closes_runners(sf, workflow_runner):
    async def flow(run: Run, data: Empty) -> str:
        return "ok"

    define("t.quick", flow)
    runner = workflow_runner(sf)
    await runner.start("t.quick")
    assert await runner.run_until_idle() is RunStatus.COMPLETED
    assert dispatch._local is not None


async def test_fake_workflows_records_starts(db, fake_workflows):
    assert isinstance(fake_workflows, FakeWorkflows)
    first = await start_workflow(db, "billing.dunning", Order(order_id="o-9"), key="o-9")
    again = await start_workflow(db, "billing.dunning", {"order_id": "o-9"}, key="o-9")
    claimed = await start_workflow(db, "billing.refund", {"order_id": "o-1"}, claims=["ok"])

    assert first.created and not again.created and again.run_id == first.run_id
    assert claimed.tokens == {"ok": f"fake-token:{claimed.run_id}:ok"}
    fake_workflows.assert_started("billing.dunning", input={"order_id": "o-9"}, count=1)
    fake_workflows.assert_started("billing.refund", input=Order(order_id="o-1"))
    fake_workflows.assert_not_started("billing.other")
    with pytest.raises(AssertionError):
        fake_workflows.assert_started("billing.other")
    with pytest.raises(AssertionError):
        fake_workflows.assert_started("billing.dunning", count=2)
    with pytest.raises(AssertionError):
        fake_workflows.assert_not_started()


@pytest.mark.unbound_tenant
async def test_runner_binds_its_tenant_when_none_is(sf, workflow_runner):
    async def flow(run: Run, data: Empty) -> str:
        return "ok"

    define("t.tenant", flow)
    runner = workflow_runner(sf, tenant="acme")
    await runner.start("t.tenant")
    assert await runner.run_until_idle() is RunStatus.COMPLETED
    assert (await runner.get()).tenant_id == "acme"
