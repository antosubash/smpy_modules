"""Tests for ``workflows.approval_requested`` notifications (user, role, tenant scoping)."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from background_tasks.core import sync_db
from pydantic import BaseModel
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db.scoping.query_filter import EngineTenancy, bind_engine_policy
from sm_workflows.api.resume import resume
from sm_workflows.api.start import start_workflow
from sm_workflows.contracts import Run, workflow
from sm_workflows.core import constants as c
from sm_workflows.core.notifications import notify_approval_requested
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


async def test_approval_requested_notifies_assigned_user_once(notif_sf, captured_notifications):
    @workflow("t.user_approval", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("approval", user_id="approver-1")
        decision = await run.wait_for("approval", model=_Decision, timeout=timedelta(days=1))
        return {"approved": decision.approved}

    async with notif_sf() as db:
        started = await start_workflow(db, "t.user_approval", {}, initiator_user_id="starter-1")
        await db.commit()

    assert await advance_run(notif_sf, started.run_id) is AdvanceOutcome.PROGRESSED
    notes = captured_notifications.for_user("approver-1")
    assert len(notes) == 1
    assert notes[0].kind == c.NOTIF_KIND_APPROVAL_REQUESTED
    assert notes[0].link == c.INBOX_VIEW_PATH
    assert "t.user_approval" in notes[0].title

    # Re-notifying the same wait occurrence is deduplicated.
    async with notif_sf() as db:
        step_out = (
            await db.execute(
                select(col(WorkflowStep.output)).where(
                    col(WorkflowStep.run_id) == started.run_id,
                    col(WorkflowStep.name) == "approval",
                )
            )
        ).scalar_one()
        await notify_approval_requested(
            db,
            tenant_id="default",
            run_id=started.run_id,
            run_name="t.user_approval",
            wait_name="approval",
            occurrence_id=step_out["wait_id"],
            user_id="approver-1",
            role=None,
        )
    assert len(captured_notifications.for_user("approver-1")) == 1


async def test_approval_requested_notifies_active_platform_role_holders(
    notif_sf, captured_notifications
):
    u_active = uuid.uuid4()
    u_disabled = uuid.uuid4()
    u_inactive = uuid.uuid4()
    u_other = uuid.uuid4()
    role_id = uuid.uuid4()
    async with notif_sf() as db:
        db.add(Role(id=role_id, name="manager"))
        db.add_all(
            [
                User(id=u_active, email="a@example.test", is_active=True),
                User(id=u_disabled, email="d@example.test", is_active=True, disabled_at=utcnow()),
                User(id=u_inactive, email="i@example.test", is_active=False),
                User(id=u_other, email="o@example.test", is_active=True),
            ]
        )
        await db.flush()
        db.add_all(
            [
                UserRole(user_id=u_active, role_id=role_id),
                UserRole(user_id=u_disabled, role_id=role_id),
                UserRole(user_id=u_inactive, role_id=role_id),
            ]
        )
        await db.commit()

    @workflow("t.role_approval", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("manager_signoff", role="manager")
        decision = await run.wait_for("manager_signoff", model=_Decision)
        return {"approved": decision.approved}

    async with notif_sf() as db:
        started = await start_workflow(db, "t.role_approval", {})
        await db.commit()

    assert await advance_run(notif_sf, started.run_id) is AdvanceOutcome.PROGRESSED
    assert [n.user_id for n in captured_notifications.items] == [str(u_active)]
    assert captured_notifications.for_user(str(u_active))[0].link == c.INBOX_VIEW_PATH


async def test_combined_user_and_role_binding_enforces_both(notif_sf, captured_notifications):
    u_with_role = uuid.uuid4()
    u_without_role = uuid.uuid4()
    u_other_holder = uuid.uuid4()
    role_id = uuid.uuid4()
    async with notif_sf() as db:
        db.add(Tenant(id="default", slug="default", name="Default"))
        db.add(Role(id=role_id, name="approver"))
        db.add_all(
            [
                User(id=u_with_role, email="ok@example.test", is_active=True),
                User(id=u_without_role, email="no@example.test", is_active=True),
                User(id=u_other_holder, email="other@example.test", is_active=True),
            ]
        )
        await db.flush()
        db.add_all(
            [
                UserRole(user_id=u_with_role, role_id=role_id),
                UserRole(user_id=u_other_holder, role_id=role_id),
                Membership(tenant_id="default", user_id=str(u_with_role), role="admin"),
                Membership(tenant_id="default", user_id=str(u_other_holder), role="admin"),
            ]
        )
        await db.commit()

    async with notif_sf() as db:
        # Platform role combined binding: only u_with_role qualifies.
        assert (
            await notify_approval_requested(
                db,
                tenant_id="default",
                run_id="r-plat-ok",
                run_name="t.comb",
                wait_name="w",
                occurrence_id="1",
                user_id=str(u_with_role),
                role="approver",
            )
            is True
        )
        assert (
            await notify_approval_requested(
                db,
                tenant_id="default",
                run_id="r-plat-no",
                run_name="t.comb",
                wait_name="w",
                occurrence_id="1",
                user_id=str(u_without_role),
                role="approver",
            )
            is False
        )
        # Tenant role combined binding: only u_with_role qualifies.
        assert (
            await notify_approval_requested(
                db,
                tenant_id="default",
                run_id="r-ten-ok",
                run_name="t.comb",
                wait_name="w",
                occurrence_id="1",
                user_id=str(u_with_role),
                role="tenant:admin",
            )
            is True
        )
        assert (
            await notify_approval_requested(
                db,
                tenant_id="default",
                run_id="r-ten-no",
                run_name="t.comb",
                wait_name="w",
                occurrence_id="1",
                user_id=str(u_without_role),
                role="tenant:admin",
            )
            is False
        )

    assert [n.user_id for n in captured_notifications.items] == [str(u_with_role), str(u_with_role)]
    assert captured_notifications.for_user(str(u_without_role)) == []
    assert captured_notifications.for_user(str(u_other_holder)) == []


@pytest.mark.unbound_tenant
async def test_multi_tenant_default_org_still_enforces_membership(
    db_state, notif_sf, captured_notifications, monkeypatch
):
    strict = EngineTenancy(tenant_strict=True, default_tenant_id="default")
    bind_engine_policy(db_state.engine.sync_engine, strict)
    monkeypatch.setattr(sync_db, "engine_tenancy", lambda: strict)
    u_default = uuid.uuid4()
    u_other = uuid.uuid4()
    role_id = uuid.uuid4()
    async with notif_sf() as db:
        db.add_all(
            [
                Tenant(id="default", slug="default", name="Default Org"),
                Tenant(id="other", slug="other", name="Other Org"),
            ]
        )
        db.add(Role(id=role_id, name="reviewer"))
        db.add_all(
            [
                User(id=u_default, email="d@example.test", is_active=True),
                User(id=u_other, email="o@example.test", is_active=True),
            ]
        )
        await db.flush()
        db.add_all(
            [
                UserRole(user_id=u_default, role_id=role_id),
                UserRole(user_id=u_other, role_id=role_id),
                Membership(tenant_id="default", user_id=str(u_default), role="member"),
                Membership(tenant_id="other", user_id=str(u_other), role="member"),
            ]
        )
        await db.commit()

    @workflow("t.mt_default", version=1)
    async def wf(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        await run.token("review", role="reviewer")
        decision = await run.wait_for("review", model=_Decision)
        return {"approved": decision.approved}

    with tenant_scope("default"):
        async with notif_sf() as db:
            started = await start_workflow(db, "t.mt_default", {})
            await db.commit()

    assert await advance_run(notif_sf, started.run_id) is AdvanceOutcome.PROGRESSED
    assert [n.user_id for n in captured_notifications.items] == [str(u_default)]
    assert captured_notifications.for_user(str(u_other)) == []


async def test_approval_skips_unbound_and_already_answered_waits(notif_sf, captured_notifications):
    @workflow("t.unbound", version=1)
    async def wf_unbound(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        decision = await run.wait_for("open", model=_Decision)
        return {"approved": decision.approved}

    @workflow("t.early", version=1)
    async def wf_early(run: Run, data: _Empty) -> dict[str, bool]:
        del data
        decision = await run.wait_for("early", model=_Decision)
        return {"approved": decision.approved}

    async with notif_sf() as db:
        s1 = await start_workflow(db, "t.unbound", {})
        s2 = await start_workflow(db, "t.early", {}, claims=["early"])
        await resume(db, s2.tokens["early"], {"approved": True})
        await db.commit()

    assert await advance_run(notif_sf, s1.run_id) is AdvanceOutcome.SUSPENDED
    assert await advance_run(notif_sf, s2.run_id) is AdvanceOutcome.COMPLETED
    assert captured_notifications.items == []
