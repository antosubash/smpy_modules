"""Billing notifications: failure isolation, savepoints, and dedupe-key boundaries."""

from __future__ import annotations

import builtins
from datetime import UTC, datetime

import pytest
from simple_module_db import finalize_session, tenant_context
from sm_billing.core import constants as c
from sm_billing.core import notifications
from sm_billing.core._notification_format import DEDUPE_KEY_MAX, dedupe_key
from sm_billing.models import Subscription
from sm_billing.subscriptions.sync import apply_snapshot
from sqlalchemy import select, text
from tenants.models import Membership

from tests.conftest import make_user
from tests.core._notification_helpers import NOTIF_MODULES, make_import_blocker, notif_snap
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


async def test_rollback_notify_failure_and_absent_module_never_break_sync(app, monkeypatch):
    owner_id = await make_user(app, "safe@acme.test")
    async with app.state.sm.db.session_factory() as session:
        tenant = await make_tenant(session)
        plan = await make_plan(session, "team")
        await make_sub(session, tenant, plan, provider_subscription_id="sub_safe_1")
        session.add(Membership(tenant_id=tenant.id, user_id=owner_id, role=c.TENANT_ROLE_OWNER))
        await finalize_session(session)
        tenant_id = tenant.id

    # Rollback discards the notification row with the subscription change.
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(
            session,
            app,
            notif_snap(tenant_id, sub_id="sub_safe_1", status="past_due"),
            provider="stripe",
        )
        await session.rollback()
    with tenant_context(tenant_id):
        async with app.state.sm.db.session_factory() as session:
            assert (await session.execute(select(Notification))).scalars().all() == []

    # A runtime error inside notify() is contained by the savepoint; subscription still commits.
    async def _boom(*args, **kwargs):
        raise RuntimeError("notification backend down")

    with monkeypatch.context() as mp:
        mp.setattr("sm_notifications.contracts.notify", _boom)
        async with app.state.sm.db.session_factory() as session:
            sub = await apply_snapshot(
                session,
                app,
                notif_snap(tenant_id, sub_id="sub_safe_1", status="past_due"),
                provider="stripe",
            )
            await finalize_session(session)
            assert sub.status == c.SubscriptionStatus.PAST_DUE

    # When sm_notifications cannot be imported, sync still succeeds cleanly.
    with monkeypatch.context() as mp:
        mp.setattr(builtins, "__import__", make_import_blocker())
        async with app.state.sm.db.session_factory() as session:
            sub = await apply_snapshot(
                session,
                app,
                notif_snap(tenant_id, sub_id="sub_safe_1", status="unpaid"),
                provider="stripe",
            )
            await finalize_session(session)
            assert sub.status == c.SubscriptionStatus.UNPAID

    # When notifications module is not mounted on app.state, sync succeeds cleanly.
    monkeypatch.delattr(app.state, c.NOTIF_STATE_ATTR)
    async with app.state.sm.db.session_factory() as session:
        sub = await apply_snapshot(
            session,
            app,
            notif_snap(tenant_id, sub_id="sub_safe_1", status="canceled"),
            provider="stripe",
        )
        await finalize_session(session)
        assert sub.status == c.SubscriptionStatus.CANCELED


async def test_db_error_during_recipient_lookup_does_not_abort_billing_tx(app, monkeypatch):
    owner_id = await make_user(app, "db-err@acme.test")
    async with app.state.sm.db.session_factory() as session:
        tenant = await make_tenant(session)
        plan = await make_plan(session, "team")
        await make_sub(session, tenant, plan, provider_subscription_id="sub_dberr_1")
        session.add(Membership(tenant_id=tenant.id, user_id=owner_id, role=c.TENANT_ROLE_OWNER))
        await finalize_session(session)
        tenant_id = tenant.id

    async def _broken_lookup(db, _app, _subject):
        async with db.begin_nested():
            await db.execute(text("SELECT * FROM sm_nonexistent_billing_notif_table"))
        return []

    monkeypatch.setattr(notifications, "resolve_recipients", _broken_lookup)
    async with app.state.sm.db.session_factory() as session:
        sub = await apply_snapshot(
            session,
            app,
            notif_snap(tenant_id, sub_id="sub_dberr_1", status="past_due"),
            provider="stripe",
        )
        await finalize_session(session)
        assert sub.status == c.SubscriptionStatus.PAST_DUE

    async with app.state.sm.db.session_factory() as session:
        persisted = (
            await session.execute(select(Subscription).where(Subscription.tenant_id == tenant_id))
        ).scalar_one()
        assert persisted.status == c.SubscriptionStatus.PAST_DUE


async def test_one_failed_payload_does_not_suppress_other_independent_notice(
    app, monkeypatch, captured_notifications
):
    owner_id = await make_user(app, "partial@acme.test")
    async with app.state.sm.db.session_factory() as session:
        tenant = await make_tenant(session)
        plan = await make_plan(session, "team")
        await make_sub(session, tenant, plan, provider_subscription_id="sub_part_1")
        session.add(Membership(tenant_id=tenant.id, user_id=owner_id, role=c.TENANT_ROLE_OWNER))
        await finalize_session(session)
        tenant_id = tenant.id

    from sm_notifications.contracts import notify as real_notify

    async def _fail_payment_only(db, **kwargs):
        if kwargs.get("kind") == c.NOTIF_KIND_PAYMENT_FAILED:
            raise RuntimeError("transient error on payment_failed")
        return await real_notify(db, **kwargs)

    monkeypatch.setattr("sm_notifications.contracts.notify", _fail_payment_only)
    async with app.state.sm.db.session_factory() as session:
        sub = await apply_snapshot(
            session,
            app,
            notif_snap(
                tenant_id, sub_id="sub_part_1", status="past_due", cancel_at_period_end=True
            ),
            provider="stripe",
        )
        await finalize_session(session)
        assert sub.status == c.SubscriptionStatus.PAST_DUE

    notes = captured_notifications.for_user(owner_id)
    assert len(notes) == 1
    assert notes[0].kind == c.NOTIF_KIND_SUBSCRIPTION_ENDING


def test_dedupe_key_boundaries_and_hashing():
    period_end = datetime(2026, 12, 1, tzinfo=UTC)
    ts = str(int(period_end.timestamp()))
    prefix = "billing:payment_failed:"
    suffix = f":{ts}:past_due"

    # Exactly 128 chars: stays raw.
    exact_sub = Subscription(
        tenant_id="t1",
        plan_id=1,
        provider_subscription_id="x" * (DEDUPE_KEY_MAX - len(prefix) - len(suffix)),
        current_period_end=period_end,
    )
    k_exact = dedupe_key("payment_failed", exact_sub, "past_due")
    assert len(k_exact) == DEDUPE_KEY_MAX
    assert k_exact.endswith(suffix)

    # 129 chars: hashed deterministically and <= 128.
    over_sub = Subscription(
        tenant_id="t1",
        plan_id=1,
        provider_subscription_id="x" * (DEDUPE_KEY_MAX - len(prefix) - len(suffix) + 1),
        current_period_end=period_end,
    )
    k_over_1 = dedupe_key("payment_failed", over_sub, "past_due")
    k_over_2 = dedupe_key("payment_failed", over_sub, "past_due")
    assert k_over_1 == k_over_2
    assert len(k_over_1) <= DEDUPE_KEY_MAX
    assert not k_over_1.endswith(suffix)

    # 255-char provider IDs with shared prefix produce distinct <=128 keys.
    long_a = Subscription(
        tenant_id="t1",
        plan_id=1,
        provider_subscription_id="s" * 254 + "a",
        current_period_end=period_end,
    )
    long_b = Subscription(
        tenant_id="t1",
        plan_id=1,
        provider_subscription_id="s" * 254 + "b",
        current_period_end=period_end,
    )
    ka = dedupe_key("payment_failed", long_a, "past_due")
    kb = dedupe_key("payment_failed", long_b, "past_due")
    assert len(ka) <= DEDUPE_KEY_MAX and len(kb) <= DEDUPE_KEY_MAX
    assert ka != kb
