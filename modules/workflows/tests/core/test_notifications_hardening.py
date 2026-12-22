"""Hardening regression tests: runner isolation, first-batch race, retry lease, suspended tenant."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from background_tasks.core import sync_db
from pydantic import BaseModel
from sm_notifications.core import worker as notif_worker
from sm_workflows.api.control import retry
from sm_workflows.api.resume import resume_by_name
from sm_workflows.api.start import start_workflow
from sm_workflows.contracts import Run, workflow
from sm_workflows.core import notification_recipients as recip_mod
from sm_workflows.core import notifications as notif_mod
from sm_workflows.core.tenancy import tenant_scope
from sm_workflows.engine import AdvanceOutcome, advance_run
from sm_workflows.testing import WorkflowTestRunner
from tenants.models import Membership, Tenant, TenantStatus
from users.models import Role, User, UserRole


class _Empty(BaseModel):
    pass


class _Decision(BaseModel):
    approved: bool


async def test_workflow_runner_isolates_notifications_to_runner_db(
    notif_sf, captured_notifications, monkeypatch
):
    worker_touched = False

    def _forbidden_worker():
        nonlocal worker_touched
        worker_touched = True
        raise AssertionError("worker_session_factory must not be touched by WorkflowTestRunner")

    monkeypatch.setattr(notif_worker, "worker_session_factory", _forbidden_worker)

    @workflow("t.runner_iso_wait", version=1)
    async def wf_wait(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("approval", user_id="approver-1")
        decision = await run.wait_for("approval", model=_Decision)
        return {"approved": decision.approved}

    @workflow("t.runner_iso_fail", version=1)
    async def wf_fail(run: Run, data: _Empty) -> dict[str, str]:
        del data
        await run.step("boom", lambda: (_ for _ in ()).throw(RuntimeError("fail")), retries=1)
        return {}

    async with WorkflowTestRunner(notif_sf) as runner:
        r_wait = await runner.start("t.runner_iso_wait")
        await runner.run_until_idle(r_wait)
        r_fail = await runner.start("t.runner_iso_fail", initiator_user_id="starter-1")
        await runner.run_until_idle(r_fail)

    assert worker_touched is False
    assert len(captured_notifications.for_user("approver-1")) == 1
    assert len(captured_notifications.for_user("starter-1")) == 1


async def test_first_batch_skips_when_wait_answered_during_recipient_resolution(
    notif_sf, captured_notifications, monkeypatch
):
    @workflow("t.first_batch_race", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("approval", user_id="approver-1")
        decision = await run.wait_for("approval", model=_Decision)
        return {"approved": decision.approved}

    async with notif_sf() as db:
        started = await start_workflow(db, "t.first_batch_race", {})
        await db.commit()

    orig_iter = notif_mod.iter_approval_recipient_batches

    async def _answer_before_first_batch(db, tenant_id, **kwargs):
        async with notif_sf() as other_db:
            await resume_by_name(
                other_db,
                started.run_id,
                "approval",
                {"approved": True},
                principal=SimpleNamespace(id="approver-1", roles=()),
            )
            await other_db.commit()
        async for batch in orig_iter(db, tenant_id, **kwargs):
            yield batch

    monkeypatch.setattr(notif_mod, "iter_approval_recipient_batches", _answer_before_first_batch)

    assert await advance_run(notif_sf, started.run_id) is AdvanceOutcome.PROGRESSED
    assert captured_notifications.items == []


async def test_concurrent_retry_during_failure_notification_does_not_hit_busy(
    notif_sf, captured_notifications, monkeypatch
):
    attempts = 0

    @workflow("t.retry_race", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, int]:
        nonlocal attempts
        del data

        def _flaky() -> int:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("transient")
            return attempts

        return {"ok": await run.step("work", _flaky, retries=1)}

    async with notif_sf() as db:
        started = await start_workflow(db, "t.retry_race", {}, initiator_user_id="starter-1")
        await db.commit()

    orig_notify_fail = notif_mod.notify_run_failed
    retry_outcomes: list[AdvanceOutcome] = []

    async def _retry_during_notify(db, **kwargs):
        if not retry_outcomes:
            async with notif_sf() as other_db:
                assert await retry(other_db, started.run_id) is True
                await other_db.commit()
            retry_outcomes.append(await advance_run(notif_sf, started.run_id))
        return await orig_notify_fail(db, **kwargs)

    monkeypatch.setattr("sm_workflows.engine.advance.notify_run_failed", _retry_during_notify)

    assert await advance_run(notif_sf, started.run_id) is AdvanceOutcome.FAILED
    assert retry_outcomes == [AdvanceOutcome.COMPLETED]
    assert len(captured_notifications.for_user("starter-1")) == 1


@pytest.mark.unbound_tenant
async def test_suspended_tenant_receives_no_approval_notifications(
    notif_sf, captured_notifications
):
    u_susp = uuid.uuid4()
    u_act = uuid.uuid4()
    role_id = uuid.uuid4()
    async with notif_sf() as db:
        db.add_all(
            [
                Tenant(id="susp", slug="susp", name="Suspended", status=TenantStatus.SUSPENDED),
                Tenant(id="act", slug="act", name="Active", status=TenantStatus.ACTIVE),
            ]
        )
        db.add(Role(id=role_id, name="reviewer"))
        db.add_all(
            [
                User(id=u_susp, email="s@example.test", is_active=True),
                User(id=u_act, email="a@example.test", is_active=True),
            ]
        )
        await db.flush()
        db.add_all(
            [
                UserRole(user_id=u_susp, role_id=role_id),
                UserRole(user_id=u_act, role_id=role_id),
                Membership(tenant_id="susp", user_id=str(u_susp), role="admin"),
                Membership(tenant_id="act", user_id=str(u_act), role="admin"),
            ]
        )
        await db.commit()

    for tenant_id, uid in (("susp", str(u_susp)), ("act", str(u_act))):
        with tenant_scope(tenant_id):
            async with notif_sf() as db:
                for idx, (u, r) in enumerate(
                    ((uid, None), (None, "tenant:admin"), (None, "reviewer"), (uid, "tenant:admin"))
                ):
                    await notif_mod.notify_approval_requested(
                        db,
                        tenant_id=tenant_id,
                        run_id=f"r-{tenant_id}-{idx}",
                        run_name="t.susp",
                        wait_name="w",
                        occurrence_id="1",
                        user_id=u,
                        role=r,
                    )

    assert captured_notifications.for_user(str(u_susp)) == []
    assert len(captured_notifications.for_user(str(u_act))) == 4


def test_unknown_tenancy_config_fails_closed_for_default_tenant(monkeypatch):
    fake_db = SimpleNamespace(info={}, sync_session=SimpleNamespace())
    monkeypatch.setattr(recip_mod, "engine_policy", lambda _s: None)
    monkeypatch.setattr(sync_db, "worker_tenancy", lambda: None)
    assert recip_mod._is_single_tenant(fake_db, "default") is False  # type: ignore[arg-type]


async def test_noncanonical_uuid_combined_binding_is_rejected(notif_sf, captured_notifications):
    uid = uuid.uuid4()
    role_id = uuid.uuid4()
    async with notif_sf() as db:
        db.add(Role(id=role_id, name="approver"))
        db.add(User(id=uid, email="u@example.test", is_active=True))
        await db.flush()
        db.add(UserRole(user_id=uid, role_id=role_id))
        await db.commit()

    async with notif_sf() as db:
        for bad_id in (str(uid).upper(), uid.hex):
            assert (
                await notif_mod.notify_approval_requested(
                    db,
                    tenant_id="default",
                    run_id=f"r-{bad_id[:8]}",
                    run_name="t.uuid",
                    wait_name="w",
                    occurrence_id="1",
                    user_id=bad_id,
                    role="approver",
                )
                is False
            )
    assert captured_notifications.items == []


async def test_overlapping_runners_route_notifications_to_own_db(notif_sf, captured_notifications):
    @workflow("t.overlap", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("approval", user_id="approver-1")
        decision = await run.wait_for("approval", model=_Decision)
        return {"approved": decision.approved}

    runner_a = WorkflowTestRunner(notif_sf)
    run_id = await runner_a.start("t.overlap")
    # Opening a second runner with a failing session factory must not hijack runner_a.
    runner_b = WorkflowTestRunner(
        SimpleNamespace(
            state=SimpleNamespace(
                sm=SimpleNamespace(
                    db=SimpleNamespace(
                        session_factory=lambda: (_ for _ in ()).throw(AssertionError("wrong db"))
                    )
                )
            )
        )
    )
    try:
        await runner_a.run_until_idle(run_id)
    finally:
        # Last opened, first closed: each puts back the dispatcher it found.
        runner_b.close()
        runner_a.close()
    assert len(captured_notifications.for_user("approver-1")) == 1
