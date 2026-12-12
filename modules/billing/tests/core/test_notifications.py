"""Billing notifications: kind registration, transitions, dedupe, and failure isolation."""

from __future__ import annotations

import builtins
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from simple_module_db import finalize_session, tenant_context
from sm_billing.contracts.provider import SubscriptionSnapshot, WebhookEvent
from sm_billing.core import constants as c
from sm_billing.core import notifications
from sm_billing.module import BillingModule
from sm_billing.subscriptions.sync import apply_snapshot
from sqlalchemy import select
from tenants.models import Membership

from tests.conftest import MODULES, make_user
from tests.support.fake_provider import GOOD_SIGNATURE, SIGNATURE_HEADER, FakeProvider
from tests.support.helpers import make_plan, make_sub, make_tenant

sm_notifications = pytest.importorskip("sm_notifications")
from sm_notifications.contracts import get_kind  # noqa: E402
from sm_notifications.models import Notification  # noqa: E402
from sm_notifications.module import NotificationsModule  # noqa: E402


@pytest.fixture
def settings(settings):
    settings.modules_enabled = [*MODULES, "BackgroundTasks", "realtime", "Notifications"]
    return settings


@pytest.fixture(autouse=True)
def _capture_delivery_tasks(captured_tasks):
    yield captured_tasks


def _snap(
    tenant_id: str,
    *,
    sub_id: str = "sub_notif_1",
    status: str = "active",
    cancel_at_period_end: bool = False,
    period_end: datetime | None = datetime(2026, 12, 1, tzinfo=UTC),
) -> SubscriptionSnapshot:
    return SubscriptionSnapshot(
        id=sub_id,
        customer_id="cus_notif_1",
        tenant_id=tenant_id,
        status=status,
        price_id="price_team_m",
        quantity=1,
        trial_end=None,
        current_period_end=period_end,
        cancel_at_period_end=cancel_at_period_end,
    )


def _lookup_locale_key(catalogue: dict, key: str) -> str:
    parts = key.split(".")
    assert parts[0] == c.LOCALE_NAMESPACE
    node: object = catalogue
    for part in parts[1:]:
        assert isinstance(node, dict) and part in node, f"missing key {key!r}"
        node = node[part]
    assert isinstance(node, str) and node.strip()
    return node


def test_kinds_registered_at_import_with_locale_keys_and_optional_dep(monkeypatch):
    assert NotificationsModule().meta.name in BillingModule().meta.optional_depends_on
    assert notifications.register_notification_kinds() is True

    locales_dir = Path(BillingModule().locale_dirs()[c.LOCALE_NAMESPACE])
    en = json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))
    de = json.loads((locales_dir / "de.json").read_text(encoding="utf-8"))

    for key, label_key in (
        (c.NOTIF_KIND_PAYMENT_FAILED, c.NOTIF_LABEL_PAYMENT_FAILED),
        (c.NOTIF_KIND_SUBSCRIPTION_ENDING, c.NOTIF_LABEL_SUBSCRIPTION_ENDING),
    ):
        spec = get_kind(key)
        assert spec.label_key == label_key
        assert spec.digestible is False
        _lookup_locale_key(en, label_key)
        _lookup_locale_key(de, label_key)

    real_import = builtins.__import__

    def _block_notifications(name, *args, **kwargs):
        if name == "sm_notifications.contracts" or name.startswith("sm_notifications."):
            raise ImportError("notifications not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_notifications)
    assert notifications.register_notification_kinds() is False


async def test_payment_failed_and_unpaid_notify_owners_and_dedupe_webhooks(
    app, captured_notifications
):
    provider = FakeProvider()
    app.state.sm_billing.provider = provider
    owner_id = await make_user(app, "owner@acme.test")
    member_id = await make_user(app, "member@acme.test")

    async with app.state.sm.db.session_factory() as session:
        tenant = await make_tenant(session)
        plan = await make_plan(session, "team")
        await make_sub(session, tenant, plan, provider_subscription_id="sub_pay_1")
        session.add(Membership(tenant_id=tenant.id, user_id=owner_id, role=c.TENANT_ROLE_OWNER))
        session.add(Membership(tenant_id=tenant.id, user_id=member_id, role="member"))
        await finalize_session(session)
        tenant_id = tenant.id

    past_due = _snap(tenant_id, sub_id="sub_pay_1", status="past_due")
    provider.snapshots["sub_pay_1"] = past_due
    provider.events["evt_pd_1"] = WebhookEvent(
        id="evt_pd_1", type="customer.subscription.updated", subscription_id="sub_pay_1"
    )
    provider.events["evt_pd_2"] = WebhookEvent(
        id="evt_pd_2", type="customer.subscription.updated", subscription_id="sub_pay_1"
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        r1 = await client.post(
            c.WEBHOOK_PATH, content=b"evt_pd_1", headers={SIGNATURE_HEADER: GOOD_SIGNATURE}
        )
        r2 = await client.post(
            c.WEBHOOK_PATH, content=b"evt_pd_2", headers={SIGNATURE_HEADER: GOOD_SIGNATURE}
        )
    assert r1.status_code == 200 and r2.status_code == 200

    owner_notes = captured_notifications.for_user(owner_id)
    assert len(owner_notes) == 1
    assert owner_notes[0].kind == c.NOTIF_KIND_PAYMENT_FAILED
    assert owner_notes[0].link == "/billing/"
    assert captured_notifications.for_user(member_id) == []

    # Transition to unpaid sends a second payment_failed notice (mentioning suspension).
    unpaid = _snap(tenant_id, sub_id="sub_pay_1", status="unpaid")
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(session, app, unpaid, provider=provider.name)
        await finalize_session(session)

    owner_notes = captured_notifications.for_user(owner_id)
    assert len(owner_notes) == 2
    assert owner_notes[1].kind == c.NOTIF_KIND_PAYMENT_FAILED
    assert "suspended" in (owner_notes[1].body or "").lower()


async def test_subscription_ending_scheduled_and_canceled_dedupe(app, captured_notifications):
    owner_id = await make_user(app, "ending@acme.test")
    async with app.state.sm.db.session_factory() as session:
        tenant = await make_tenant(session)
        plan = await make_plan(session, "team")
        await make_sub(session, tenant, plan, provider_subscription_id="sub_end_1")
        session.add(Membership(tenant_id=tenant.id, user_id=owner_id, role=c.TENANT_ROLE_OWNER))
        await finalize_session(session)
        tenant_id = tenant.id

    ending = _snap(tenant_id, sub_id="sub_end_1", status="active", cancel_at_period_end=True)
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(session, app, ending, provider=c.PROVIDER_STRIPE)
        await finalize_session(session)
    # Repeat sync of same scheduled-end snapshot does not duplicate.
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(session, app, ending, provider=c.PROVIDER_STRIPE)
        await finalize_session(session)

    notes = captured_notifications.for_user(owner_id)
    assert len(notes) == 1
    assert notes[0].kind == c.NOTIF_KIND_SUBSCRIPTION_ENDING
    assert notes[0].link == "/billing/"
    assert "2026-12-01" in (notes[0].body or "")

    # Canceled snapshot (even with cancel_at_period_end=True) emits only the ended notice.
    canceled = _snap(tenant_id, sub_id="sub_end_1", status="canceled", cancel_at_period_end=True)
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(session, app, canceled, provider=c.PROVIDER_STRIPE)
        await finalize_session(session)

    notes = captured_notifications.for_user(owner_id)
    assert len(notes) == 2
    assert notes[1].kind == c.NOTIF_KIND_SUBSCRIPTION_ENDING
    assert "ended" in notes[1].title.lower()


async def test_notify_failure_or_absence_never_breaks_sync_or_persists_on_rollback(
    app, monkeypatch
):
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
            _snap(tenant_id, sub_id="sub_safe_1", status="past_due"),
            provider="stripe",
        )
        await session.rollback()

    with tenant_context(tenant_id):
        async with app.state.sm.db.session_factory() as session:
            rows = (await session.execute(select(Notification))).scalars().all()
            assert rows == []

    # A runtime error inside notify() is contained by the savepoint; subscription still commits.
    async def _boom(*args, **kwargs):
        raise RuntimeError("notification backend down")

    monkeypatch.setattr("sm_notifications.contracts.notify", _boom)
    async with app.state.sm.db.session_factory() as session:
        sub = await apply_snapshot(
            session,
            app,
            _snap(tenant_id, sub_id="sub_safe_1", status="past_due"),
            provider="stripe",
        )
        await finalize_session(session)
        assert sub.status == c.SubscriptionStatus.PAST_DUE

    # When sm_notifications cannot be imported, sync still succeeds cleanly.
    real_import = builtins.__import__

    def _block_notifications(name, *args, **kwargs):
        if name == "sm_notifications.contracts" or name.startswith("sm_notifications."):
            raise ImportError("notifications not installed")
        return real_import(name, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(builtins, "__import__", _block_notifications)
        async with app.state.sm.db.session_factory() as session:
            sub = await apply_snapshot(
                session,
                app,
                _snap(tenant_id, sub_id="sub_safe_1", status="unpaid"),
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
            _snap(tenant_id, sub_id="sub_safe_1", status="canceled"),
            provider="stripe",
        )
        await finalize_session(session)
        assert sub.status == c.SubscriptionStatus.CANCELED
