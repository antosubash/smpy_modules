"""Eligibility, lease-release, and deadline tests for approval notifications."""

from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from pydantic import BaseModel
from simple_module_core.runtime.datetimes import utcnow
from sm_workflows.api.resume import resume_by_name
from sm_workflows.api.start import start_workflow
from sm_workflows.contracts import Run, workflow
from sm_workflows.core import notifications as notif_mod
from sm_workflows.core.tenancy import tenant_scope
from sm_workflows.engine import AdvanceOutcome, advance_run
from tenants.models import Membership, Tenant
from users.models import User


class _Empty(BaseModel):
    pass


class _Decision(BaseModel):
    approved: bool


@pytest.mark.unbound_tenant
async def test_direct_user_enforces_tenant_membership_and_active_status(
    notif_sf, captured_notifications
):
    u_member = uuid.uuid4()
    u_other_tenant = uuid.uuid4()
    u_inactive = uuid.uuid4()
    u_disabled = uuid.uuid4()
    async with notif_sf() as db:
        db.add_all(
            [
                Tenant(id="acme", slug="acme", name="Acme"),
                Tenant(id="other", slug="other", name="Other"),
            ]
        )
        db.add_all(
            [
                User(id=u_member, email="m@example.test", is_active=True),
                User(id=u_other_tenant, email="o@example.test", is_active=True),
                User(id=u_inactive, email="i@example.test", is_active=False),
                User(id=u_disabled, email="d@example.test", is_active=True, disabled_at=utcnow()),
            ]
        )
        await db.flush()
        db.add_all(
            [
                Membership(tenant_id="acme", user_id=str(u_member), role="member"),
                Membership(tenant_id="other", user_id=str(u_other_tenant), role="member"),
                Membership(tenant_id="acme", user_id=str(u_inactive), role="member"),
                Membership(tenant_id="acme", user_id=str(u_disabled), role="member"),
            ]
        )
        await db.commit()

    with tenant_scope("acme"):
        async with notif_sf() as db:
            for idx, target in enumerate((u_member, u_other_tenant, u_inactive, u_disabled)):
                await notif_mod.notify_approval_requested(
                    db,
                    tenant_id="acme",
                    run_id=f"r-direct-{idx}",
                    run_name="t.direct",
                    wait_name="w",
                    occurrence_id="1",
                    user_id=str(target),
                    role=None,
                )

    assert [n.user_id for n in captured_notifications.items] == [str(u_member)]


@pytest.mark.unbound_tenant
async def test_tenant_role_and_combined_binding_exclude_inactive_and_disabled(
    notif_sf, captured_notifications
):
    u_active = uuid.uuid4()
    u_inactive = uuid.uuid4()
    u_disabled = uuid.uuid4()
    async with notif_sf() as db:
        db.add(Tenant(id="acme", slug="acme", name="Acme"))
        db.add_all(
            [
                User(id=u_active, email="a@example.test", is_active=True),
                User(id=u_inactive, email="i@example.test", is_active=False),
                User(id=u_disabled, email="d@example.test", is_active=True, disabled_at=utcnow()),
            ]
        )
        await db.flush()
        db.add_all(
            [
                Membership(tenant_id="acme", user_id=str(u_active), role="admin"),
                Membership(tenant_id="acme", user_id=str(u_inactive), role="admin"),
                Membership(tenant_id="acme", user_id=str(u_disabled), role="admin"),
            ]
        )
        await db.commit()

    with tenant_scope("acme"):
        async with notif_sf() as db:
            await notif_mod.notify_approval_requested(
                db,
                tenant_id="acme",
                run_id="r-trole",
                run_name="t.trole",
                wait_name="gate",
                occurrence_id="1",
                user_id=None,
                role="tenant:admin",
            )
            for idx, uid in enumerate((u_active, u_inactive, u_disabled)):
                await notif_mod.notify_approval_requested(
                    db,
                    tenant_id="acme",
                    run_id=f"r-tcomb-{idx}",
                    run_name="t.tcomb",
                    wait_name="gate",
                    occurrence_id="1",
                    user_id=str(uid),
                    role="tenant:admin",
                )

    assert [n.user_id for n in captured_notifications.items] == [str(u_active), str(u_active)]


async def test_wait_deadline_shorter_than_token_ttl_skips_notification(
    notif_sf, clock, captured_notifications, monkeypatch
):
    clock.freeze()

    @workflow("t.short_wait_ttl", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("approval", ttl=timedelta(days=1), user_id="approver-1")
        decision = await run.wait_for("approval", model=_Decision, timeout=timedelta(minutes=5))
        return {"approved": decision.approved}

    async with notif_sf() as db:
        started = await start_workflow(db, "t.short_wait_ttl", {})
        await db.commit()

    orig_notify = notif_mod.notify_parked_approval

    async def _expire_wait_then_notify(db, **kwargs):
        clock.advance(timedelta(minutes=6))
        return await orig_notify(db, **kwargs)

    monkeypatch.setattr(
        "sm_workflows.engine.advance.notify_parked_approval", _expire_wait_then_notify
    )

    assert await advance_run(notif_sf, started.run_id) is AdvanceOutcome.PROGRESSED
    assert captured_notifications.items == []


@pytest.mark.unbound_tenant
async def test_concurrent_resume_during_fanout_advances_without_busy_and_stops_later_batches(
    notif_sf, captured_notifications, monkeypatch
):
    uids = [uuid.uuid4() for _ in range(501)]
    async with notif_sf() as db:
        db.add(Tenant(id="acme", slug="acme", name="Acme"))
        db.add_all(
            [User(id=uid, email=f"u{i}@example.test", is_active=True) for i, uid in enumerate(uids)]
        )
        await db.flush()
        db.add_all([Membership(tenant_id="acme", user_id=str(uid), role="admin") for uid in uids])
        await db.commit()

    @workflow("t.fanout_race", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("gate", role="tenant:admin")
        decision = await run.wait_for("gate", model=_Decision)
        return {"approved": decision.approved}

    with tenant_scope("acme"):
        async with notif_sf() as db:
            started = await start_workflow(db, "t.fanout_race", {})
            await db.commit()

    orig_send = notif_mod._send
    batches_sent = 0
    concurrent_outcome: list[AdvanceOutcome] = []

    async def _send_and_resume(**kwargs):
        nonlocal batches_sent
        batches_sent += 1
        result = await orig_send(**kwargs)
        if batches_sent == 1:
            with tenant_scope("acme"):
                async with notif_sf() as other_db:
                    await resume_by_name(
                        other_db,
                        started.run_id,
                        "gate",
                        {"approved": True},
                        principal=SimpleNamespace(id=str(uids[0]), roles=("tenant:admin",)),
                    )
                    await other_db.commit()
            concurrent_outcome.append(await advance_run(notif_sf, started.run_id))
        return result

    monkeypatch.setattr(notif_mod, "_send", _send_and_resume)

    assert await advance_run(notif_sf, started.run_id) is AdvanceOutcome.PROGRESSED
    assert concurrent_outcome == [AdvanceOutcome.COMPLETED]
    assert batches_sent == 1
    assert len(captured_notifications.items) == 500
