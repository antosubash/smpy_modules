"""Billing notifications: kind registration, transitions, localization, and dedupe."""

from __future__ import annotations

import builtins
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from simple_module_db import finalize_session
from sm_billing.core import constants as c
from sm_billing.core import notifications
from sm_billing.core.subject_keys import subject_for_user
from sm_billing.module import BillingModule
from sm_billing.subscriptions.sync import apply_snapshot
from tenants.models import Membership

from tests.conftest import make_user
from tests.core._notification_helpers import NOTIF_MODULES, make_import_blocker, notif_snap
from tests.support.helpers import make_plan, make_sub, make_tenant
from tests.support.subscription_helpers import _fake, _post_webhook

pytest.importorskip("sm_notifications")
from sm_notifications.contracts import get_kind
from sm_notifications.module import NotificationsModule


@pytest.fixture
def settings(settings):
    settings.modules_enabled = list(NOTIF_MODULES)
    return settings


@pytest.fixture(autouse=True)
def _capture_delivery_tasks(captured_tasks):
    yield captured_tasks


def _lookup_locale_key(catalogue: dict, key: str) -> str:
    parts = key.split(".")
    assert parts[0] == c.LOCALE_NAMESPACE
    node: object = catalogue
    for part in parts[1:]:
        assert isinstance(node, dict) and part in node, f"missing key {key!r}"
        node = node[part]
    assert isinstance(node, str) and node.strip()
    return node


def test_kinds_registered_at_import_in_fresh_process_and_idempotent(monkeypatch):
    assert NotificationsModule().meta.name in BillingModule().meta.optional_depends_on

    # Verify importing sm_billing.module alone registers both kinds (worker invariant).
    probe = (
        "import sm_billing.module\n"
        "from sm_billing.core import constants as c\n"
        "from sm_notifications.contracts import get_kind\n"
        "for k, lk in ("
        "(c.NOTIF_KIND_PAYMENT_FAILED, c.NOTIF_LABEL_PAYMENT_FAILED), "
        "(c.NOTIF_KIND_SUBSCRIPTION_ENDING, c.NOTIF_LABEL_SUBSCRIPTION_ENDING)):\n"
        "    spec = get_kind(k)\n"
        "    assert spec.label_key == lk and spec.digestible is False\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe], check=False, capture_output=True, text=True
    )
    assert proc.returncode == 0, proc.stderr

    # Explicit call is idempotent and returns True when installed, False when absent.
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
        _lookup_locale_key(en, label_key)
        _lookup_locale_key(de, label_key)

    monkeypatch.setattr(builtins, "__import__", make_import_blocker())
    assert notifications.register_notification_kinds() is False


async def test_payment_failed_and_unpaid_notify_owners_and_dedupe_webhooks(
    app, captured_notifications
):
    provider = _fake(app)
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

    provider.snapshots["sub_pay_1"] = notif_snap(tenant_id, sub_id="sub_pay_1", status="past_due")
    r1 = await _post_webhook(app, provider, "evt_pd_1", sid="sub_pay_1")
    r2 = await _post_webhook(app, provider, "evt_pd_2", sid="sub_pay_1")
    assert r1.status_code == 200 and r2.status_code == 200

    owner_notes = captured_notifications.for_user(owner_id)
    assert len(owner_notes) == 1
    assert owner_notes[0].kind == c.NOTIF_KIND_PAYMENT_FAILED
    assert owner_notes[0].link == "/billing/"
    assert captured_notifications.for_user(member_id) == []

    # Transition to unpaid sends a second payment_failed notice (mentioning suspension).
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(
            session,
            app,
            notif_snap(tenant_id, sub_id="sub_pay_1", status="unpaid"),
            provider=provider.name,
        )
        await finalize_session(session)

    owner_notes = captured_notifications.for_user(owner_id)
    assert len(owner_notes) == 2
    assert owner_notes[1].kind == c.NOTIF_KIND_PAYMENT_FAILED
    assert "suspended" in (owner_notes[1].body or "").lower()


async def test_folded_provider_statuses_do_not_emit_misleading_notices(app, captured_notifications):
    owner_id = await make_user(app, "folded@acme.test")
    async with app.state.sm.db.session_factory() as session:
        tenant = await make_tenant(session)
        plan = await make_plan(session, "team")
        await make_sub(
            session,
            tenant,
            plan,
            status=c.SubscriptionStatus.TRIALING,
            provider_subscription_id="sub_fold_1",
        )
        session.add(Membership(tenant_id=tenant.id, user_id=owner_id, role=c.TENANT_ROLE_OWNER))
        await finalize_session(session)
        tenant_id = tenant.id

    # trialing -> paused (maps to UNPAID for entitlements, not a payment failure)
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(
            session,
            app,
            notif_snap(tenant_id, sub_id="sub_fold_1", status="paused"),
            provider=c.PROVIDER_STRIPE,
        )
        await finalize_session(session)

    # incomplete -> incomplete_expired (abandoned checkout, not a paid subscription ending)
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(
            session,
            app,
            notif_snap(tenant_id, sub_id="sub_fold_1", status="incomplete"),
            provider=c.PROVIDER_STRIPE,
        )
        await apply_snapshot(
            session,
            app,
            notif_snap(tenant_id, sub_id="sub_fold_1", status="incomplete_expired"),
            provider=c.PROVIDER_STRIPE,
        )
        await finalize_session(session)

    assert captured_notifications.for_user(owner_id) == []


async def test_subscription_ending_scheduled_rescheduled_and_canceled(app, captured_notifications):
    owner_id = await make_user(app, "ending@acme.test")
    async with app.state.sm.db.session_factory() as session:
        tenant = await make_tenant(session)
        plan = await make_plan(session, "team")
        await make_sub(session, tenant, plan, provider_subscription_id="sub_end_1")
        session.add(Membership(tenant_id=tenant.id, user_id=owner_id, role=c.TENANT_ROLE_OWNER))
        await finalize_session(session)
        tenant_id = tenant.id

    ending = notif_snap(tenant_id, sub_id="sub_end_1", status="active", cancel_at_period_end=True)
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(session, app, ending, provider=c.PROVIDER_STRIPE)
        await finalize_session(session)
    # Repeat sync of same scheduled-end snapshot does not duplicate.
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(session, app, ending, provider=c.PROVIDER_STRIPE)
        await finalize_session(session)

    # Rescheduling the ending date emits a new notice with the updated date.
    moved = notif_snap(
        tenant_id,
        sub_id="sub_end_1",
        status="active",
        cancel_at_period_end=True,
        period_end=datetime(2027, 1, 15, tzinfo=UTC),
    )
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(session, app, moved, provider=c.PROVIDER_STRIPE)
        await finalize_session(session)

    # Canceled snapshot (even with cancel_at_period_end=True) emits only the ended notice.
    canceled = notif_snap(
        tenant_id, sub_id="sub_end_1", status="canceled", cancel_at_period_end=True
    )
    async with app.state.sm.db.session_factory() as session:
        await apply_snapshot(session, app, canceled, provider=c.PROVIDER_STRIPE)
        await finalize_session(session)

    notes = captured_notifications.for_user(owner_id)
    assert len(notes) == 3
    assert "2026-12-01" in (notes[0].body or "")
    assert "2027-01-15" in (notes[1].body or "")
    assert "ended" in notes[2].title.lower()


async def test_german_locale_localizes_persisted_titles_and_bodies(
    app, monkeypatch, captured_notifications
):
    monkeypatch.setattr(app.state.sm.settings, "i18n_default_locale", "de", raising=False)
    owner_id = await make_user(app, "de-owner@acme.test")
    async with app.state.sm.db.session_factory() as session:
        tenant = await make_tenant(session)
        plan = await make_plan(session, "team")
        await make_sub(session, tenant, plan, provider_subscription_id="sub_de_1")
        session.add(Membership(tenant_id=tenant.id, user_id=owner_id, role=c.TENANT_ROLE_OWNER))
        await finalize_session(session)
        tid = tenant.id

    for snap in (
        notif_snap(tid, sub_id="sub_de_1", status="past_due"),
        notif_snap(tid, sub_id="sub_de_1", status="unpaid"),
        notif_snap(tid, sub_id="sub_de_1", status="active", cancel_at_period_end=True),
        notif_snap(tid, sub_id="sub_de_1", status="canceled"),
    ):
        async with app.state.sm.db.session_factory() as session:
            await apply_snapshot(session, app, snap, provider=c.PROVIDER_STRIPE)
            await finalize_session(session)

    notes = captured_notifications.for_user(owner_id)
    assert [n.title for n in notes] == [
        "Zahlung fehlgeschlagen",
        "Zahlung fehlgeschlagen",
        "Abonnement zum Ablauf vorgemerkt",
        "Abonnement abgelaufen",
    ]
    assert "gesperrt" in (notes[1].body or "")
    assert "2026-12-01" in (notes[2].body or "")
    assert "Standardtarif" in (notes[3].body or "")


async def test_german_locale_user_mode_unpaid_copy(
    user_mode_app, monkeypatch, captured_notifications
):
    monkeypatch.setattr(
        user_mode_app.state.sm.settings, "i18n_default_locale", "de-AT", raising=False
    )
    uid = await make_user(user_mode_app, "de-user@acme.test")
    async with user_mode_app.state.sm.db.session_factory() as session:
        await make_plan(session, "team")
        await apply_snapshot(
            session,
            user_mode_app,
            notif_snap(subject_for_user(uid), sub_id="sub_de_u", status="unpaid"),
            provider=c.PROVIDER_STRIPE,
        )
        await finalize_session(session)
    user_notes = captured_notifications.for_user(uid)
    assert len(user_notes) == 1
    assert user_notes[0].title == "Zahlung fehlgeschlagen"
    assert "Standardtarif" in (user_notes[0].body or "")
