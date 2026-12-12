"""Realtime channel authorization, registration, and webhook invalidation broadcasts."""

from __future__ import annotations

import asyncio
import builtins
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from simple_module_core.access.resources import ResourcePolicy, ResourcePrincipal
from simple_module_db.engine.callbacks import run_on_commit_callbacks
from simple_module_db.scoping.tenancy import DEFAULT_TENANT_ID
from sm_billing.contracts.provider import SubscriptionSnapshot, WebhookEvent
from sm_billing.core import constants as c
from sm_billing.core import realtime
from sm_billing.core.subject_keys import subject_for_user
from sm_billing.module import BillingModule
from sm_billing.subscriptions.sync import apply_snapshot
from tenants.core.constants import SESSION_ACTIVE_TENANT, TenantStatus
from tenants.models import Membership

from tests.support.fake_provider import GOOD_SIGNATURE, SIGNATURE_HEADER, FakeProvider
from tests.support.helpers import make_plan, make_sub, make_tenant

sm_realtime = pytest.importorskip("sm_realtime")
from sm_realtime.contracts.testing import capture_broadcasts  # noqa: E402
from sm_realtime.core.settings import RealtimeServices, RealtimeSettings  # noqa: E402
from sm_realtime.module import RealtimeModule  # noqa: E402
from sm_realtime.web.origin import current_origin_stream  # noqa: E402


def _fake_request(
    app: FastAPI,
    *,
    user: object | None = None,
    tenant_id: str | None = None,
    tenant_role: str | None = None,
    tenant_suspended: bool = False,
    session_data: dict[str, object] | None = None,
):
    state = SimpleNamespace(
        user=user,
        tenant_id=tenant_id,
        tenant_role=tenant_role,
        tenant_suspended=tenant_suspended,
    )
    scope = {"session": session_data} if session_data is not None else {}
    return SimpleNamespace(app=app, state=state, scope=scope)


def test_billing_subject_policy_conforms_to_resource_policy_and_module_dep():
    assert isinstance(realtime.BILLING_SUBJECT_POLICY, ResourcePolicy)
    assert RealtimeModule().meta.name in BillingModule().meta.optional_depends_on


async def test_authorize_billing_tenant_mode_permissions_and_isolation(app):
    viewer = ResourcePrincipal(user_id="u1", permissions=frozenset({c.PERM_VIEW}))
    anon = ResourcePrincipal(user_id=None, permissions=frozenset({c.PERM_VIEW}))
    no_perm = ResourcePrincipal(user_id="u1", permissions=frozenset())

    req = _fake_request(app, user=SimpleNamespace(id="u1"), tenant_id="acme", tenant_role="owner")
    no_tenant_req = _fake_request(
        app, user=SimpleNamespace(id="u1"), tenant_id=None, tenant_role=None
    )

    assert await realtime.authorize_billing(req, viewer, "acme") is True  # type: ignore[arg-type]
    assert await realtime.authorize_billing(req, viewer, "other") is False  # type: ignore[arg-type]
    assert await realtime.authorize_billing(req, viewer, None) is False  # type: ignore[arg-type]
    assert await realtime.authorize_billing(req, viewer, "") is False  # type: ignore[arg-type]
    assert await realtime.authorize_billing(req, anon, "acme") is False  # type: ignore[arg-type]
    assert await realtime.authorize_billing(req, no_perm, "acme") is False  # type: ignore[arg-type]
    assert await realtime.authorize_billing(no_tenant_req, viewer, "acme") is False  # type: ignore[arg-type]


async def test_authorize_billing_restore_mode_allows_owner_of_suspended_tenant(app):
    owner_id = str(uuid.uuid4())
    async with app.state.sm.db.session_factory() as session:
        tenant = await make_tenant(session)
        tenant.status = TenantStatus.SUSPENDED
        plan = await make_plan(session, "team")
        await make_sub(
            session,
            tenant,
            plan,
            status=c.SubscriptionStatus.UNPAID,
            suspended_by_billing=True,
        )
        session.add(Membership(tenant_id=tenant.id, user_id=owner_id, role=c.TENANT_ROLE_OWNER))
        await session.commit()
        tenant_id = tenant.id

    owner_principal = ResourcePrincipal(user_id=owner_id, permissions=frozenset())
    req = _fake_request(
        app,
        user=SimpleNamespace(id=owner_id),
        tenant_id=None,
        tenant_role=None,
        tenant_suspended=True,
        session_data={SESSION_ACTIVE_TENANT: tenant_id},
    )

    assert await realtime.authorize_billing(req, owner_principal, tenant_id) is True  # type: ignore[arg-type]
    assert await realtime.authorize_billing(req, owner_principal, "other-tenant") is False  # type: ignore[arg-type]


async def test_authorize_billing_user_mode_isolates_per_user(app, monkeypatch):
    monkeypatch.setattr(app.state, c.SUBJECTS_STATE_ATTR, c.SUBJECT_MODE_USER)
    uid = uuid.uuid4()
    other_uid = uuid.uuid4()
    own_subject = subject_for_user(uid)
    other_subject = subject_for_user(other_uid)

    viewer = ResourcePrincipal(user_id=str(uid), permissions=frozenset({c.PERM_VIEW}))
    no_perm = ResourcePrincipal(user_id=str(uid), permissions=frozenset())
    req = _fake_request(app, user=SimpleNamespace(id=uid))

    assert await realtime.authorize_billing(req, viewer, own_subject) is True  # type: ignore[arg-type]
    assert await realtime.authorize_billing(req, viewer, other_subject) is False  # type: ignore[arg-type]
    assert await realtime.authorize_billing(req, viewer, DEFAULT_TENANT_ID) is False  # type: ignore[arg-type]
    assert await realtime.authorize_billing(req, no_perm, own_subject) is False  # type: ignore[arg-type]


async def test_register_realtime_channel_mounted_idempotent_and_absent(monkeypatch):
    bare_app = FastAPI()
    assert realtime.register_realtime_channel(bare_app) is False

    mounted_app = FastAPI()
    mounted_app.state.sm_realtime = RealtimeServices(settings=RealtimeSettings())
    assert realtime.register_realtime_channel(mounted_app) is True
    assert c.REALTIME_CHANNEL in mounted_app.state.sm_realtime.channels
    assert realtime.register_realtime_channel(mounted_app) is True

    real_import = builtins.__import__

    def _block_realtime(name, *args, **kwargs):
        if name == "sm_realtime.contracts" or name.startswith("sm_realtime."):
            raise ImportError("realtime not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_realtime)
    assert realtime.register_realtime_channel(mounted_app) is False
    assert await realtime.broadcast_subscription_updated("acme") is False


async def test_broadcast_user_subject_respects_custom_single_tenant_and_origin(app, monkeypatch):
    subject = subject_for_user(uuid.uuid4())
    with capture_broadcasts() as captured:
        sent = await realtime.broadcast_subscription_updated(subject)
    assert sent is True
    assert len(captured.messages) == 1
    msg = captured.messages[0]
    assert (msg.channel, msg.key, msg.event, msg.only) == (
        c.REALTIME_CHANNEL,
        subject,
        c.REALTIME_EVENT_UPDATED,
        c.REALTIME_ONLY,
    )
    assert msg.tenant == DEFAULT_TENANT_ID
    assert msg.exclude is None

    # Configured single-tenant ID is used when notify_subscription_after_commit receives app.
    monkeypatch.setattr(app.state.sm.db, "default_tenant_id", "custom-single", raising=False)
    token = current_origin_stream.set("stream-origin-1")
    try:
        with capture_broadcasts() as captured:
            async with app.state.sm.db.session_factory() as session:
                realtime.notify_subscription_after_commit(session, subject, app=app)
                await session.commit()
                await run_on_commit_callbacks(session)
    finally:
        current_origin_stream.reset(token)

    assert len(captured.messages) == 1
    assert captured.messages[0].tenant == "custom-single"
    assert captured.messages[0].exclude == "stream-origin-1"


async def test_webhook_broadcasts_after_commit_and_not_on_rollback_or_failure(app):
    provider = FakeProvider()
    app.state.sm_billing.provider = provider
    async with app.state.sm.db.session_factory() as session:
        tenant = await make_tenant(session)
        await make_plan(session, "team", limits={"tenants.seats": 10})
        await session.commit()
        tenant_id = tenant.id

    snap = SubscriptionSnapshot(
        id="sub_live_1",
        customer_id="cus_live_1",
        tenant_id=tenant_id,
        status="active",
        price_id="price_team_m",
        quantity=2,
        trial_end=None,
        current_period_end=datetime(2026, 11, 1, tzinfo=UTC),
        cancel_at_period_end=False,
    )

    with capture_broadcasts() as captured:
        async with app.state.sm.db.session_factory() as session:
            await apply_snapshot(session, app, snap, provider=provider.name)
            assert captured.messages == []
            await session.rollback()
            # A subsequent commit on the same session must not run discarded callbacks.
            await session.commit()
            await run_on_commit_callbacks(session)
    assert captured.messages == []

    provider.events["evt_bad"] = WebhookEvent(
        id="evt_bad", type="customer.subscription.updated", subscription_id="sub_bad"
    )
    provider.snapshots["sub_bad"] = SubscriptionSnapshot(
        id="sub_bad",
        customer_id="cus_live_1",
        tenant_id=tenant_id,
        status="active",
        price_id="price_unknown",
        quantity=1,
        trial_end=None,
        current_period_end=datetime(2026, 11, 1, tzinfo=UTC),
        cancel_at_period_end=False,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        with capture_broadcasts() as captured:
            bad_resp = await client.post(
                c.WEBHOOK_PATH, content=b"evt_bad", headers={SIGNATURE_HEADER: GOOD_SIGNATURE}
            )
            await asyncio.sleep(0)
        assert bad_resp.status_code == 500
        assert captured.messages == []

        provider.events["evt_ok"] = WebhookEvent(
            id="evt_ok", type="customer.subscription.updated", subscription_id="sub_live_1"
        )
        provider.snapshots["sub_live_1"] = snap
        with capture_broadcasts() as captured:
            ok_resp = await client.post(
                c.WEBHOOK_PATH, content=b"evt_ok", headers={SIGNATURE_HEADER: GOOD_SIGNATURE}
            )
            await asyncio.sleep(0)

    assert ok_resp.status_code == 200
    assert len(captured.messages) == 1
    msg = captured.messages[0]
    assert (msg.channel, msg.key, msg.event, msg.only, msg.tenant, msg.exclude) == (
        c.REALTIME_CHANNEL,
        tenant_id,
        c.REALTIME_EVENT_UPDATED,
        c.REALTIME_ONLY,
        tenant_id,
        None,
    )
