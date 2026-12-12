"""Tests for ``workflows.approval_requested`` notifications (user, role, tenant scoping)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from background_tasks.core import sync_db
from pydantic import BaseModel
from simple_module_core.runtime.datetimes import utcnow
from sm_notifications.core import worker as notif_worker
from sm_notifications.models import Base as NotifBase
from sm_workflows.api.resume import resume
from sm_workflows.api.start import start_workflow
from sm_workflows.contracts import Run, workflow
from sm_workflows.core import constants as c
from sm_workflows.core.notifications import notify_approval_requested
from sm_workflows.core.tenancy import tenant_scope
from sm_workflows.engine import AdvanceOutcome, advance_run
from tenants.models import Base as TenantsBase
from tenants.models import Membership, Tenant
from users.models import Base as UsersBase
from users.models import Role, User, UserRole


class _Empty(BaseModel):
    pass


class _Decision(BaseModel):
    approved: bool


@pytest_asyncio.fixture
async def notif_sf(db_state, monkeypatch):
    """Add notifications, users, and tenants tables to ``db_state`` and wire worker DB."""
    async with db_state.engine.begin() as conn:
        for meta in (NotifBase.metadata, UsersBase.metadata, TenantsBase.metadata):
            await conn.run_sync(meta.create_all)
    monkeypatch.setattr(notif_worker, "worker_session_factory", lambda: db_state.session_factory)
    monkeypatch.setattr(sync_db, "worker_tenancy", lambda: None)
    monkeypatch.setattr(
        sync_db,
        "engine_tenancy",
        lambda: SimpleNamespace(tenant_strict=False, default_tenant_id="default"),
    )
    return db_state.session_factory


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

    # Re-notifying the same wait is deduplicated.
    async with notif_sf() as db:
        await notify_approval_requested(
            db,
            tenant_id="default",
            run_id=started.run_id,
            run_name="t.user_approval",
            wait_name="approval",
            token_id=1,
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
