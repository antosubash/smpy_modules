"""Edge-case and scale tests for ``workflows.approval_requested`` notifications."""

from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from pydantic import BaseModel
from sm_workflows.api.control import replay_from
from sm_workflows.api.resume import resume_by_name
from sm_workflows.api.start import start_workflow
from sm_workflows.contracts import Run, workflow
from sm_workflows.core import notifications as notif_mod
from sm_workflows.core.tenancy import tenant_scope
from sm_workflows.engine import AdvanceOutcome, advance_run
from sm_workflows.models import WorkflowStep
from sqlalchemy import select
from sqlmodel import col
from tenants.models import Membership, Tenant
from users.models import Role, User, UserRole


class _Empty(BaseModel):
    pass


class _Decision(BaseModel):
    approved: bool


async def test_expired_bound_token_does_not_notify_when_parking(
    notif_sf, clock, captured_notifications
):
    clock.freeze()

    @workflow("t.expired_before_wait", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("approval", ttl=timedelta(minutes=5), user_id="approver-1")
        await run.sleep("delay", timedelta(minutes=10))
        decision = await run.wait_for("approval", model=_Decision)
        return {"approved": decision.approved}

    async with notif_sf() as db:
        started = await start_workflow(db, "t.expired_before_wait", {})
        await db.commit()

    assert await advance_run(notif_sf, started.run_id) is AdvanceOutcome.PROGRESSED
    clock.advance(timedelta(minutes=11))
    assert await advance_run(notif_sf, started.run_id) in (
        AdvanceOutcome.PROGRESSED,
        AdvanceOutcome.SUSPENDED,
    )
    assert captured_notifications.items == []


async def test_concurrently_consumed_token_skips_stale_notification(
    notif_sf, captured_notifications, monkeypatch
):
    @workflow("t.race_resume", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("approval", user_id="approver-1")
        decision = await run.wait_for("approval", model=_Decision)
        return {"approved": decision.approved}

    async with notif_sf() as db:
        started = await start_workflow(db, "t.race_resume", {})
        await db.commit()

    orig_notify = notif_mod.notify_parked_approval

    async def _consume_then_notify(db, **kwargs):
        async with notif_sf() as other_db:
            await resume_by_name(
                other_db,
                kwargs["run_id"],
                kwargs["wait_name"],
                {"approved": True},
                principal=SimpleNamespace(id="approver-1", roles=()),
            )
            await other_db.commit()
        return await orig_notify(db, **kwargs)

    monkeypatch.setattr("sm_workflows.engine.advance.notify_parked_approval", _consume_then_notify)

    assert await advance_run(notif_sf, started.run_id) is AdvanceOutcome.PROGRESSED
    assert captured_notifications.items == []


async def test_replay_from_wait_notifies_again_while_keeping_dedupe(
    notif_sf, captured_notifications
):
    @workflow("t.replay_approval", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("approval", user_id="approver-1")
        decision = await run.wait_for("approval", model=_Decision)
        return {"approved": decision.approved}

    async with notif_sf() as db:
        started = await start_workflow(db, "t.replay_approval", {})
        await db.commit()

    # First approval occurrence -> 1 notification.
    assert await advance_run(notif_sf, started.run_id) is AdvanceOutcome.PROGRESSED
    first_notes = captured_notifications.for_user("approver-1")
    assert len(first_notes) == 1

    # Answer and complete the run.
    async with notif_sf() as db:
        await resume_by_name(
            db,
            started.run_id,
            "approval",
            {"approved": True},
            principal=SimpleNamespace(id="approver-1", roles=()),
        )
        await db.commit()
    assert await advance_run(notif_sf, started.run_id) is AdvanceOutcome.COMPLETED

    # Replay from the wait step (seq=1) reopens the SAME token row id.
    async with notif_sf() as db:
        assert await replay_from(db, started.run_id, 1) is True
        await db.commit()

    assert await advance_run(notif_sf, started.run_id) in (
        AdvanceOutcome.PROGRESSED,
        AdvanceOutcome.SUSPENDED,
    )
    notes = captured_notifications.for_user("approver-1")
    assert len(notes) == 2

    # Re-notifying the second occurrence stays deduplicated.
    async with notif_sf() as db:
        step_out = (
            await db.execute(
                select(col(WorkflowStep.output)).where(
                    col(WorkflowStep.run_id) == started.run_id,
                    col(WorkflowStep.name) == "approval",
                )
            )
        ).scalar_one()
        await notif_mod.notify_approval_requested(
            db,
            tenant_id="default",
            run_id=started.run_id,
            run_name="t.replay_approval",
            wait_name="approval",
            occurrence_id=step_out["wait_id"],
            user_id="approver-1",
            role=None,
        )
    assert len(captured_notifications.for_user("approver-1")) == 2


@pytest.mark.parametrize("count", [499, 500, 501])
@pytest.mark.unbound_tenant
async def test_role_fanout_paginates_past_500_for_tenant_and_platform_roles(
    notif_sf, captured_notifications, count: int
):
    role_id = uuid.uuid4()
    uids = [uuid.uuid4() for _ in range(count)]
    async with notif_sf() as db:
        db.add(Tenant(id="acme", slug="acme", name="Acme"))
        db.add(Role(id=role_id, name="reviewer"))
        db.add_all(
            [User(id=uid, email=f"u{i}@example.test", is_active=True) for i, uid in enumerate(uids)]
        )
        await db.flush()
        db.add_all([UserRole(user_id=uid, role_id=role_id) for uid in uids])
        db.add_all([Membership(tenant_id="acme", user_id=str(uid), role="admin") for uid in uids])
        await db.commit()

    with tenant_scope("acme"):
        async with notif_sf() as db:
            assert (
                await notif_mod.notify_approval_requested(
                    db,
                    tenant_id="acme",
                    run_id=f"r-tenant-{count}",
                    run_name="t.scale",
                    wait_name="gate",
                    occurrence_id="occ-1",
                    user_id=None,
                    role="tenant:admin",
                )
                is True
            )
            # Repeat is deduplicated across all pages.
            await notif_mod.notify_approval_requested(
                db,
                tenant_id="acme",
                run_id=f"r-tenant-{count}",
                run_name="t.scale",
                wait_name="gate",
                occurrence_id="occ-1",
                user_id=None,
                role="tenant:admin",
            )
            assert (
                await notif_mod.notify_approval_requested(
                    db,
                    tenant_id="acme",
                    run_id=f"r-plat-{count}",
                    run_name="t.scale",
                    wait_name="review",
                    occurrence_id="occ-1",
                    user_id=None,
                    role="reviewer",
                )
                is True
            )
            await notif_mod.notify_approval_requested(
                db,
                tenant_id="acme",
                run_id=f"r-plat-{count}",
                run_name="t.scale",
                wait_name="review",
                occurrence_id="occ-1",
                user_id=None,
                role="reviewer",
            )

    tenant_notified = {
        n.user_id for n in captured_notifications.items if " on gate." in (n.body or "")
    }
    plat_notified = {
        n.user_id for n in captured_notifications.items if " on review." in (n.body or "")
    }
    expected = {str(uid) for uid in uids}
    assert tenant_notified == expected
    assert plat_notified == expected
    assert len(captured_notifications.items) == 2 * count


@pytest.mark.unbound_tenant
async def test_approval_requested_tenant_role_and_tenant_isolation(
    notif_sf, captured_notifications
):
    u_acme = uuid.uuid4()
    u_other = uuid.uuid4()
    role_id = uuid.uuid4()
    async with notif_sf() as db:
        db.add_all(
            [
                Tenant(id="acme", slug="acme", name="Acme"),
                Tenant(id="other", slug="other", name="Other"),
            ]
        )
        db.add(Role(id=role_id, name="reviewer"))
        db.add_all(
            [
                User(id=u_acme, email="acme@example.test", is_active=True),
                User(id=u_other, email="other@example.test", is_active=True),
            ]
        )
        await db.flush()
        db.add_all(
            [
                UserRole(user_id=u_acme, role_id=role_id),
                UserRole(user_id=u_other, role_id=role_id),
                Membership(tenant_id="acme", user_id=str(u_acme), role="admin"),
                Membership(tenant_id="acme", user_id="member-1", role="member"),
                Membership(tenant_id="other", user_id=str(u_other), role="admin"),
            ]
        )
        await db.commit()

    @workflow("t.tenant_role", version=1)
    async def wf_tenant(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("gate", role="tenant:admin")
        decision = await run.wait_for("gate", model=_Decision)
        return {"approved": decision.approved}

    @workflow("t.platform_role_scoped", version=1)
    async def wf_platform(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("review", role="reviewer")
        decision = await run.wait_for("review", model=_Decision)
        return {"approved": decision.approved}

    with tenant_scope("acme"):
        async with notif_sf() as db:
            s1 = await start_workflow(db, "t.tenant_role", {})
            s2 = await start_workflow(db, "t.platform_role_scoped", {})
            await db.commit()

    assert await advance_run(notif_sf, s1.run_id) is AdvanceOutcome.PROGRESSED
    assert await advance_run(notif_sf, s2.run_id) is AdvanceOutcome.PROGRESSED
    assert [n.user_id for n in captured_notifications.items] == [str(u_acme), str(u_acme)]
    assert captured_notifications.for_user(str(u_other)) == []
