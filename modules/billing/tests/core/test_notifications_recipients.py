"""Billing notifications: recipient eligibility, batching, and tenant isolation."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from simple_module_db import finalize_session, tenant_context
from simple_module_db.scoping.tenancy import DEFAULT_TENANT_ID
from sm_billing.core import constants as c
from sm_billing.core.subject_keys import subject_for_user
from sm_billing.subscriptions.sync import apply_snapshot
from sqlalchemy import select
from tenants.models import Membership, Tenant
from users.core.bootstrap import ensure_admin_role
from users.models import User, UserRole

from tests.conftest import make_user
from tests.core._notification_helpers import NOTIF_MODULES, notif_snap
from tests.support.helpers import make_plan, make_sub, make_tenant

pytest.importorskip("sm_notifications")
from sm_notifications.models import Notification


@pytest.fixture
def settings(settings):
    settings.modules_enabled = list(NOTIF_MODULES)
    return settings


@pytest.fixture(autouse=True)
def _capture_delivery_tasks(captured_tasks):
    yield captured_tasks


async def test_multi_tenant_isolation_and_owner_eligibility(app, captured_notifications):
    owner_a = await make_user(app, "owner-a@x.test")
    inactive_owner = await make_user(app, "inactive-owner@x.test")
    disabled_owner = await make_user(app, "disabled-owner@x.test")
    external_owner = "ext-owner-oidc-42"
    owner_b = await make_user(app, "owner-b@x.test")
    admin_a = await make_user(app, "admin-a@x.test")

    async with app.state.sm.db.session_factory() as session:
        tenant_a = await make_tenant(session, slug="alpha")
        tenant_b = await make_tenant(session, slug="beta")
        plan = await make_plan(session, "team")
        await make_sub(session, tenant_a, plan, provider_subscription_id="sub_a")
        u_inact = await session.get(User, uuid.UUID(inactive_owner))
        u_dis = await session.get(User, uuid.UUID(disabled_owner))
        assert u_inact is not None and u_dis is not None
        u_inact.is_active = False
        u_dis.disabled_at = datetime.now(UTC)
        session.add_all(
            [
                Membership(tenant_id=tenant_a.id, user_id=owner_a, role=c.TENANT_ROLE_OWNER),
                Membership(tenant_id=tenant_a.id, user_id=inactive_owner, role=c.TENANT_ROLE_OWNER),
                Membership(tenant_id=tenant_a.id, user_id=disabled_owner, role=c.TENANT_ROLE_OWNER),
                Membership(tenant_id=tenant_a.id, user_id=external_owner, role=c.TENANT_ROLE_OWNER),
                Membership(tenant_id=tenant_a.id, user_id=admin_a, role="admin"),
                Membership(tenant_id=tenant_b.id, user_id=owner_b, role=c.TENANT_ROLE_OWNER),
            ]
        )
        await finalize_session(session)
        tid_a, tid_b = tenant_a.id, tenant_b.id

    # Simulate an admin resync running while a different tenant is bound in context.
    with tenant_context(tid_b):
        async with app.state.sm.db.session_factory() as session:
            await apply_snapshot(
                session,
                app,
                notif_snap(tid_a, sub_id="sub_a", status="past_due"),
                provider="stripe",
            )
            await finalize_session(session)

    assert len(captured_notifications.for_user(owner_a)) == 1
    assert len(captured_notifications.for_user(external_owner)) == 1
    assert captured_notifications.for_user(inactive_owner) == []
    assert captured_notifications.for_user(disabled_owner) == []
    assert captured_notifications.for_user(owner_b) == []
    assert captured_notifications.for_user(admin_a) == []

    # Rows must be stored under tenant A, never leaked into tenant B.
    with tenant_context(tid_a):
        async with app.state.sm.db.session_factory() as session:
            rows_a = (await session.execute(select(Notification))).scalars().all()
            assert {r.user_id for r in rows_a} == {owner_a, external_owner}
    with tenant_context(tid_b):
        async with app.state.sm.db.session_factory() as session:
            assert (await session.execute(select(Notification))).scalars().all() == []


async def test_user_mode_notifies_active_user_under_default_tenant_with_accurate_unpaid_copy(
    user_mode_app, captured_notifications
):
    app = user_mode_app
    active_uid = await make_user(app, "active-user@x.test")
    other_uid = await make_user(app, "other-user@x.test")
    inactive_uid = await make_user(app, "inactive-user@x.test")
    disabled_uid = await make_user(app, "disabled-user@x.test")

    async with app.state.sm.db.session_factory() as session:
        await make_plan(session, "team")
        u_inact = await session.get(User, uuid.UUID(inactive_uid))
        u_dis = await session.get(User, uuid.UUID(disabled_uid))
        assert u_inact is not None and u_dis is not None
        u_inact.is_active = False
        u_dis.disabled_at = datetime.now(UTC)
        await finalize_session(session)

    async with app.state.sm.db.session_factory() as session:
        for uid, sid, status in (
            (active_uid, "sub_u_1", "unpaid"),
            (inactive_uid, "sub_u_2", "past_due"),
            (disabled_uid, "sub_u_3", "past_due"),
        ):
            await apply_snapshot(
                session,
                app,
                notif_snap(subject_for_user(uid), sub_id=sid, status=status),
                provider="stripe",
            )
        await finalize_session(session)

    notes = captured_notifications.for_user(active_uid)
    assert len(notes) == 1
    assert notes[0].kind == c.NOTIF_KIND_PAYMENT_FAILED
    assert notes[0].link == "/billing/"
    assert "default plan" in (notes[0].body or "").lower()
    assert captured_notifications.for_user(other_uid) == []
    assert captured_notifications.for_user(inactive_uid) == []
    assert captured_notifications.for_user(disabled_uid) == []

    # Stored under DEFAULT_TENANT_ID, never under user:<uuid>.
    with tenant_context(DEFAULT_TENANT_ID):
        async with app.state.sm.db.session_factory() as session:
            rows = (await session.execute(select(Notification))).scalars().all()
            assert [r.user_id for r in rows] == [active_uid]
    with tenant_context(subject_for_user(active_uid)):
        async with app.state.sm.db.session_factory() as session:
            assert (await session.execute(select(Notification))).scalars().all() == []


async def test_single_tenant_fallback_uses_active_enabled_admin_role_only(
    single_tenant, app, monkeypatch, captured_notifications
):
    admin_uid = await make_user(app, "site-admin@x.test")
    disabled_admin_uid = await make_user(app, "disabled-admin@x.test")
    roleless_super_uid = await make_user(app, "roleless-super@x.test")
    inactive_owner_uid = await make_user(app, "inactive-default-owner@x.test")
    regular_uid = await make_user(app, "regular@x.test")

    async with app.state.sm.db.session_factory() as session:
        await make_plan(session, "team")
        admin_role = await ensure_admin_role(session)
        u_dis = await session.get(User, uuid.UUID(disabled_admin_uid))
        u_sup = await session.get(User, uuid.UUID(roleless_super_uid))
        u_own = await session.get(User, uuid.UUID(inactive_owner_uid))
        assert u_dis is not None and u_sup is not None and u_own is not None
        u_dis.disabled_at = datetime.now(UTC)
        u_sup.is_superuser = True
        u_own.is_active = False
        session.add(Tenant(id=DEFAULT_TENANT_ID, name="Default", slug="default"))
        await session.flush()
        session.add_all(
            [
                UserRole(user_id=uuid.UUID(admin_uid), role_id=admin_role.id),
                UserRole(user_id=uuid.UUID(disabled_admin_uid), role_id=admin_role.id),
                # Inactive default owner forces fallback after eligibility filtering.
                Membership(
                    tenant_id=DEFAULT_TENANT_ID,
                    user_id=inactive_owner_uid,
                    role=c.TENANT_ROLE_OWNER,
                ),
            ]
        )
        await finalize_session(session)

    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(
            session,
            app,
            notif_snap(
                DEFAULT_TENANT_ID, sub_id="sub_st_1", status="active", cancel_at_period_end=True
            ),
            provider="stripe",
        )
        await finalize_session(session)

    assert len(captured_notifications.for_user(admin_uid)) == 1
    assert captured_notifications.for_user(disabled_admin_uid) == []
    assert captured_notifications.for_user(roleless_super_uid) == []
    assert captured_notifications.for_user(inactive_owner_uid) == []
    assert captured_notifications.for_user(regular_uid) == []

    # Single-tenant unpaid without a tenant row (not suspended) accurately says
    # default plan / restore, and respects host i18n registry overrides.
    async with app.state.sm.db.session_factory() as session:
        for row in (
            await session.execute(
                select(Membership).where(Membership.tenant_id == DEFAULT_TENANT_ID)
            )
        ).scalars():
            await session.delete(row)
        default_tenant = await session.get(Tenant, DEFAULT_TENANT_ID)
        if default_tenant is not None:
            await session.delete(default_tenant)
        await finalize_session(session)

    registry = app.state.sm.i18n_registry
    real_messages = registry.messages

    def _overridden_messages(lang: str):
        merged = dict(real_messages(lang))
        if lang == "en":
            merged["billing.notifications.payment_failed_title"] = "Custom billing alert"
            merged["billing.notifications.subscription_ended_body"] = "Broken {unknown_key}"
        return merged

    monkeypatch.setattr(registry, "messages", _overridden_messages)
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(
            session,
            app,
            notif_snap(DEFAULT_TENANT_ID, sub_id="sub_st_1", status="unpaid"),
            provider="stripe",
        )
        await apply_snapshot(
            session,
            app,
            notif_snap(DEFAULT_TENANT_ID, sub_id="sub_st_1", status="canceled"),
            provider="stripe",
        )
        await finalize_session(session)
    notes = captured_notifications.for_user(admin_uid)
    unpaid_note, ended_note = notes[-2], notes[-1]
    assert unpaid_note.title == "Custom billing alert"
    assert unpaid_note.link == c.ADMIN_MENU_URL
    assert "default plan" in (unpaid_note.body or "").lower()
    assert "Team" in (ended_note.body or "") and "{unknown_key}" not in (ended_note.body or "")


async def test_more_than_500_recipients_are_batched_cleanly(
    app, monkeypatch, captured_notifications
):
    async with app.state.sm.db.session_factory() as session:
        tenant = await make_tenant(session, slug="mega-org")
        plan = await make_plan(session, "team")
        await make_sub(session, tenant, plan, provider_subscription_id="sub_501")
        owners = [f"ext-owner-{i:04d}" for i in range(501)]
        session.add_all(
            [
                Membership(tenant_id=tenant.id, user_id=uid, role=c.TENANT_ROLE_OWNER)
                for uid in owners
            ]
        )
        await finalize_session(session)
        tid = tenant.id

    from sm_notifications.contracts import notify as real_notify

    batch_sizes: list[int] = []

    async def _counting_notify(db, **kwargs):
        batch_sizes.append(len(kwargs["recipients"]))
        return await real_notify(db, **kwargs)

    monkeypatch.setattr("sm_notifications.contracts.notify", _counting_notify)
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(
            session, app, notif_snap(tid, sub_id="sub_501", status="past_due"), provider="stripe"
        )
        await finalize_session(session)

    assert batch_sizes == [500, 1]
    with tenant_context(tid):
        async with app.state.sm.db.session_factory() as session:
            rows = (await session.execute(select(Notification))).scalars().all()
            assert len(rows) == 501
            assert {r.user_id for r in rows} == set(owners)
