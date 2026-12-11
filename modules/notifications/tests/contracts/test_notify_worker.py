"""Unit tests for ``sm_notifications.contracts.notify_in_worker``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from background_tasks.core import sync_db
from simple_module_db.models.listeners import TenantIsolationError
from sm_notifications.contracts import TenantUnbound, kinds, notify_in_worker
from sm_notifications.contracts.kinds import NotificationKind, register_kind
from sm_notifications.core import constants, worker
from sm_notifications.core import settings as st
from sm_notifications.core.tenancy import TenancyMode, all_tenants, tenant_scope
from sm_notifications.delivery import worker_app
from sm_notifications.models import Delivery, Notification
from sqlalchemy import select

KIND = "demo.worker"


@pytest.fixture(autouse=True)
def _setup(monkeypatch, sf):
    monkeypatch.setattr(kinds, "_REGISTRY", {})
    register_kind(NotificationKind(KIND, "demo.worker"))
    monkeypatch.setattr(worker, "worker_session_factory", lambda: sf)
    monkeypatch.setattr(
        sync_db,
        "engine_tenancy",
        lambda: SimpleNamespace(tenant_strict=False, default_tenant_id="default"),
    )

    async def no_runtime(_db):
        return None

    monkeypatch.setattr(worker_app, "delivery_runtime", no_runtime)
    st.reset()
    yield
    st.reset()


async def _all_notifications(sf):
    async with sf() as db:
        rows = (await db.execute(all_tenants(select(Notification)))).scalars().all()
        return [(r.tenant_id, r.user_id, r.link) for r in rows]


async def _all_deliveries(sf):
    async with sf() as db:
        rows = (await db.execute(all_tenants(select(Delivery)))).scalars().all()
        return [(r.tenant_id, r.user_id, r.status) for r in rows]


@pytest.mark.unbound_tenant
async def test_single_tenant_defaults_tenant_persists_and_kicks(sf, captured_tasks):
    ids = await notify_in_worker(
        recipients=["u1"],
        kind=KIND,
        title="Done",
        body="Finished",
        link="/items/1",
        dedupe_key="k1",
    )
    assert len(ids) == 1
    assert await _all_notifications(sf) == [("default", "u1", "/items/1")]
    assert await _all_deliveries(sf) == [("default", "u1", "pending")]
    assert [t.name for t in captured_tasks.calls] == [constants.TASK_DELIVER]


@pytest.mark.unbound_tenant
async def test_multi_tenant_explicit_tenant_persists_and_kicks(sf, captured_tasks, monkeypatch):
    monkeypatch.setattr(
        sync_db,
        "engine_tenancy",
        lambda: SimpleNamespace(tenant_strict=True, default_tenant_id="default"),
    )
    ids = await notify_in_worker(
        tenant_id="acme",
        recipients=["u1", "u2"],
        kind=KIND,
        title="Ready",
        link="/runs/42",
    )
    assert len(ids) == 2
    assert sorted(await _all_notifications(sf)) == [
        ("acme", "u1", "/runs/42"),
        ("acme", "u2", "/runs/42"),
    ]
    assert sorted(await _all_deliveries(sf)) == [
        ("acme", "u1", "pending"),
        ("acme", "u2", "pending"),
    ]
    assert [t.name for t in captured_tasks.calls] == [constants.TASK_DELIVER]


@pytest.mark.unbound_tenant
async def test_multi_tenant_uses_bound_scope_and_refuses_mismatch(sf, monkeypatch):
    monkeypatch.setattr(
        sync_db,
        "engine_tenancy",
        lambda: SimpleNamespace(tenant_strict=True, default_tenant_id="default"),
    )
    with tenant_scope("acme"):
        ids = await notify_in_worker(recipients=["u1"], kind=KIND, title="In scope")
        assert len(ids) == 1
        with pytest.raises(TenantIsolationError):
            await notify_in_worker(
                tenant_id="other", recipients=["u2"], kind=KIND, title="Cross tenant"
            )
    assert await _all_notifications(sf) == [("acme", "u1", None)]


@pytest.mark.unbound_tenant
async def test_multi_tenant_missing_tenant_id_fails_closed(sf, captured_tasks, monkeypatch):
    monkeypatch.setattr(
        sync_db,
        "engine_tenancy",
        lambda: SimpleNamespace(tenant_strict=True, default_tenant_id="default"),
    )
    with pytest.raises(TenantUnbound):
        await notify_in_worker(recipients=["u1"], kind=KIND, title="Missing tenant")
    assert await _all_notifications(sf) == []
    assert captured_tasks.calls == []


@pytest.mark.unbound_tenant
async def test_multi_tenant_live_app_missing_tenant_id_fails_closed(sf):
    multi_app = SimpleNamespace(
        state=SimpleNamespace(sm_notifications=SimpleNamespace(tenancy=TenancyMode.MULTI))
    )
    st.register_live_app(multi_app)
    with pytest.raises(TenantUnbound):
        await notify_in_worker(recipients=["u1"], kind=KIND, title="Missing tenant")
    assert await _all_notifications(sf) == []


@pytest.mark.unbound_tenant
@pytest.mark.parametrize("bad", ["", "platform", "bad/tenant", "has space", "a" * 51])
async def test_invalid_tenant_id_rejected(sf, bad):
    with pytest.raises(ValueError, match="not a valid tenant id"):
        await notify_in_worker(tenant_id=bad, recipients=["u1"], kind=KIND, title="Bad tenant")
    assert await _all_notifications(sf) == []


@pytest.mark.unbound_tenant
async def test_max_length_tenant_id_accepted(sf):
    tenant = "a" * 50
    ids = await notify_in_worker(tenant_id=tenant, recipients=["u1"], kind=KIND, title="Max tenant")
    assert len(ids) == 1
    assert await _all_notifications(sf) == [(tenant, "u1", None)]


@pytest.mark.unbound_tenant
async def test_installed_origin_allows_same_origin_and_refuses_cross_origin(sf, captured_tasks):
    st.install(
        st.NotificationsServices(
            settings=st.NotificationsSettings(), public_origin="https://app.example"
        )
    )
    ids = await notify_in_worker(
        recipients=["u1"],
        kind=KIND,
        title="Same origin",
        link="https://app.example/orders/7",
    )
    assert len(ids) == 1
    with pytest.raises(ValueError, match="link must be a path or an absolute URL on this site"):
        await notify_in_worker(
            recipients=["u2"],
            kind=KIND,
            title="Cross origin",
            link="https://evil.example/orders/7",
        )
    assert await _all_notifications(sf) == [("default", "u1", "https://app.example/orders/7")]
    assert len(captured_tasks.calls) == 1


@pytest.mark.unbound_tenant
async def test_live_app_origin_allows_same_origin_and_refuses_cross_origin(sf):
    live = SimpleNamespace(
        state=SimpleNamespace(
            sm=SimpleNamespace(settings=SimpleNamespace(public_base_url="https://live.example")),
            sm_notifications=st.NotificationsServices(
                settings=st.NotificationsSettings(), tenancy=TenancyMode.SINGLE
            ),
        )
    )
    st.register_live_app(live)
    ids = await notify_in_worker(
        recipients=["u1"],
        kind=KIND,
        title="Live origin",
        link="https://live.example/runs/1",
    )
    assert len(ids) == 1
    with pytest.raises(ValueError, match="link must be a path or an absolute URL on this site"):
        await notify_in_worker(
            recipients=["u1"],
            kind=KIND,
            title="Cross origin",
            link="https://other.example/runs/1",
        )


@pytest.mark.unbound_tenant
async def test_worker_runtime_origin_and_email_disabled(sf, captured_tasks, monkeypatch):
    async def fake_runtime(_db):
        return SimpleNamespace(
            public_base_url="https://worker.example",
            settings=st.NotificationsSettings(email_enabled=False),
        )

    monkeypatch.setattr(worker_app, "delivery_runtime", fake_runtime)
    ids = await notify_in_worker(
        recipients=["u1"],
        kind=KIND,
        title="Worker origin",
        link="https://worker.example/orders/9",
    )
    assert len(ids) == 1
    assert await _all_notifications(sf) == [("default", "u1", "https://worker.example/orders/9")]
    assert await _all_deliveries(sf) == []
    assert captured_tasks.calls == []

    with pytest.raises(ValueError, match="link must be a path or an absolute URL on this site"):
        await notify_in_worker(
            recipients=["u2"],
            kind=KIND,
            title="Cross origin",
            link="https://evil.example/orders/9",
        )


@pytest.mark.unbound_tenant
async def test_no_runtime_allows_relative_link_and_refuses_absolute(sf):
    ids = await notify_in_worker(
        recipients=["u1"],
        kind=KIND,
        title="Relative",
        link="/orders/10",
    )
    assert len(ids) == 1
    with pytest.raises(ValueError, match="link must be a path or an absolute URL on this site"):
        await notify_in_worker(
            recipients=["u1"],
            kind=KIND,
            title="Absolute without origin",
            link="https://app.example/orders/10",
        )
