"""Billing notifications: recipient resolution and tenant isolation across host modes."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from simple_module_db import finalize_session, tenant_context
from simple_module_db.scoping.tenancy import DEFAULT_TENANT_ID
from sm_billing.contracts.provider import SubscriptionSnapshot
from sm_billing.core import constants as c
from sm_billing.core.subject_keys import subject_for_user
from sm_billing.subscriptions.sync import apply_snapshot
from sqlalchemy import select
from tenants.models import Membership
from users.core.constants import ADMIN_ROLE_NAME
from users.models import Role, User, UserRole

from tests.conftest import MODULES, make_user
from tests.support.helpers import make_plan, make_sub, make_tenant

pytest.importorskip("sm_notifications")
from sm_notifications.models import Notification


@pytest.fixture
def settings(settings):
    settings.modules_enabled = [*MODULES, "BackgroundTasks", "realtime", "Notifications"]
    return settings


@pytest.fixture(autouse=True)
def _capture_delivery_tasks(captured_tasks):
    yield captured_tasks


def _snap(
    subject: str,
    *,
    sub_id: str,
    status: str = "past_due",
    cancel_at_period_end: bool = False,
) -> SubscriptionSnapshot:
    return SubscriptionSnapshot(
        id=sub_id,
        customer_id=f"cus_{sub_id}",
        tenant_id=subject,
        status=status,
        price_id="price_team_m",
        quantity=1,
        trial_end=None,
        current_period_end=datetime(2026, 12, 1, tzinfo=UTC),
        cancel_at_period_end=cancel_at_period_end,
    )


async def test_multi_tenant_isolation_notifies_only_target_tenant_owners(
    app, captured_notifications
):
    owner_a = await make_user(app, "owner-a@x.test")
    owner_b = await make_user(app, "owner-b@x.test")
    admin_a = await make_user(app, "admin-a@x.test")

    async with app.state.sm.db.session_factory() as session:
        tenant_a = await make_tenant(session, slug="alpha")
        tenant_b = await make_tenant(session, slug="beta")
        plan = await make_plan(session, "team")
        await make_sub(session, tenant_a, plan, provider_subscription_id="sub_a")
        session.add_all(
            [
                Membership(tenant_id=tenant_a.id, user_id=owner_a, role=c.TENANT_ROLE_OWNER),
                Membership(tenant_id=tenant_a.id, user_id=admin_a, role="admin"),
                Membership(tenant_id=tenant_b.id, user_id=owner_b, role=c.TENANT_ROLE_OWNER),
            ]
        )
        await finalize_session(session)
        tid_a, tid_b = tenant_a.id, tenant_b.id

    # Simulate an admin resync running while a *different* tenant is bound in context.
    with tenant_context(tid_b):
        async with app.state.sm.db.session_factory() as session:
            await apply_snapshot(session, app, _snap(tid_a, sub_id="sub_a"), provider="stripe")
            await finalize_session(session)

    assert len(captured_notifications.for_user(owner_a)) == 1
    assert captured_notifications.for_user(owner_b) == []
    assert captured_notifications.for_user(admin_a) == []

    # Row must be stored under tenant A, never leaked into tenant B.
    with tenant_context(tid_a):
        async with app.state.sm.db.session_factory() as session:
            rows_a = (await session.execute(select(Notification))).scalars().all()
            assert len(rows_a) == 1
            assert rows_a[0].user_id == owner_a
    with tenant_context(tid_b):
        async with app.state.sm.db.session_factory() as session:
            rows_b = (await session.execute(select(Notification))).scalars().all()
            assert rows_b == []


async def test_user_mode_notifies_target_user_under_single_tenant_id(
    user_mode_app, monkeypatch, captured_notifications
):
    app = user_mode_app
    monkeypatch.setattr(app.state.sm.db, "default_tenant_id", "custom-single", raising=False)
    active_uid = await make_user(app, "active-user@x.test")
    other_uid = await make_user(app, "other-user@x.test")
    inactive_uid = await make_user(app, "inactive-user@x.test")

    async with app.state.sm.db.session_factory() as session:
        await make_plan(session, "team")
        inactive = await session.get(User, uuid.UUID(inactive_uid))
        assert inactive is not None
        inactive.is_active = False
        await finalize_session(session)

    active_subject = subject_for_user(active_uid)
    inactive_subject = subject_for_user(inactive_uid)

    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(
            session,
            app,
            _snap(active_subject, sub_id="sub_u_1", status="past_due"),
            provider="stripe",
        )
        await apply_snapshot(
            session,
            app,
            _snap(inactive_subject, sub_id="sub_u_2", status="past_due"),
            provider="stripe",
        )
        await finalize_session(session)

    notes = captured_notifications.for_user(active_uid)
    assert len(notes) == 1
    assert notes[0].kind == c.NOTIF_KIND_PAYMENT_FAILED
    assert notes[0].link == "/billing/"
    assert captured_notifications.for_user(other_uid) == []
    assert captured_notifications.for_user(inactive_uid) == []

    with tenant_context("custom-single"):
        async with app.state.sm.db.session_factory() as session:
            rows = (await session.execute(select(Notification))).scalars().all()
            assert len(rows) == 1
            assert rows[0].user_id == active_uid


async def test_single_tenant_mode_falls_back_to_active_platform_admins(
    single_tenant, app, captured_notifications
):
    admin_uid = await make_user(app, "site-admin@x.test")
    regular_uid = await make_user(app, "regular@x.test")

    async with app.state.sm.db.session_factory() as session:
        await make_plan(session, "team")
        role = (
            await session.execute(select(Role).where(Role.name == ADMIN_ROLE_NAME))
        ).scalar_one_or_none()
        if role is None:
            role = Role(name=ADMIN_ROLE_NAME)
            session.add(role)
            await session.flush()
        session.add(UserRole(user_id=uuid.UUID(admin_uid), role_id=role.id))
        await finalize_session(session)

    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(
            session,
            app,
            _snap(DEFAULT_TENANT_ID, sub_id="sub_st_1", status="active", cancel_at_period_end=True),
            provider="stripe",
        )
        await finalize_session(session)

    admin_notes = captured_notifications.for_user(admin_uid)
    assert len(admin_notes) == 1
    assert admin_notes[0].kind == c.NOTIF_KIND_SUBSCRIPTION_ENDING
    assert admin_notes[0].link == "/billing/"
    assert captured_notifications.for_user(regular_uid) == []
