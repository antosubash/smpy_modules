"""Regression tests for ``notify_in_worker`` runtime, tenancy, settings, and commit hooks."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from background_tasks.core import sync_db
from fastapi import FastAPI
from simple_module_db.queries.stored_settings import Setting
from sm_notifications.contracts import NotificationKind, TenantUnbound, kinds, notify_in_worker
from sm_notifications.contracts.kinds import register_kind
from sm_notifications.core import constants, live, worker
from sm_notifications.core import settings as st
from sm_notifications.core.tenancy import TenancyMode, all_tenants
from sm_notifications.delivery import worker_app
from sm_notifications.models import Delivery, Notification
from sm_notifications.module import NotificationsModule
from sqlalchemy import select

KIND = "demo.worker_runtime"


@pytest.fixture(autouse=True)
def _setup(monkeypatch, sf):
    monkeypatch.setattr(kinds, "_REGISTRY", {})
    register_kind(NotificationKind(KIND, "demo.worker_runtime"))
    monkeypatch.setattr(worker, "worker_session_factory", lambda: sf)
    monkeypatch.setattr(sync_db, "worker_tenancy", lambda: None)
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
async def test_unconfigured_multi_tenant_env_fails_closed_before_session(monkeypatch):
    monkeypatch.setenv("SM_MULTI_TENANT", "true")
    opened = False

    def fail_if_opened():
        nonlocal opened
        opened = True
        raise AssertionError("session factory must not be called")

    monkeypatch.setattr(worker, "worker_session_factory", fail_if_opened)
    with pytest.raises(TenantUnbound):
        await notify_in_worker(recipients=["u1"], kind=KIND, title="No tenant")
    assert opened is False


@pytest.mark.unbound_tenant
async def test_headless_register_settings_does_not_bypass_subsequent_hydration(
    sf, captured_tasks, monkeypatch
):
    """Real ``NotificationsModule.register_settings`` installs ``_current`` with an empty
    origin; subsequent worker calls must still resolve through ``delivery_runtime``."""
    email_flag = True

    async def fake_runtime(_db):
        headless = FastAPI()
        NotificationsModule().register_settings(headless)
        return SimpleNamespace(
            public_base_url="https://worker.example",
            settings=st.NotificationsSettings(email_enabled=email_flag),
        )

    monkeypatch.setattr(worker_app, "delivery_runtime", fake_runtime)

    ids1 = await notify_in_worker(
        recipients=["u1"],
        kind=KIND,
        title="First",
        link="https://worker.example/orders/1",
    )
    assert len(ids1) == 1
    assert st.has_installed_services() is True
    assert len(captured_tasks.calls) == 1

    email_flag = False
    ids2 = await notify_in_worker(
        recipients=["u2"],
        kind=KIND,
        title="Second",
        link="https://worker.example/orders/2",
    )
    assert len(ids2) == 1
    assert await _all_deliveries(sf) == [("default", "u1", "pending")]
    assert len(captured_tasks.calls) == 1


@pytest.mark.unbound_tenant
async def test_live_app_origin_follows_reloaded_host_settings_and_clear(sf):
    host_settings = SimpleNamespace(public_base_url="https://new.example")
    live_app = SimpleNamespace(
        state=SimpleNamespace(
            sm=SimpleNamespace(settings=SimpleNamespace(public_base_url="https://boot.example")),
            host=SimpleNamespace(settings=host_settings),
            sm_notifications=st.NotificationsServices(
                settings=st.NotificationsSettings(),
                tenancy=TenancyMode.SINGLE,
                public_origin="https://boot.example",
            ),
        )
    )
    st.install(live_app.state.sm_notifications)
    st.register_live_app(live_app)

    ids = await notify_in_worker(
        recipients=["u1"], kind=KIND, title="New", link="https://new.example/r/1"
    )
    assert len(ids) == 1
    with pytest.raises(ValueError, match="link must be a path or an absolute URL on this site"):
        await notify_in_worker(
            recipients=["u1"], kind=KIND, title="Old", link="https://boot.example/r/1"
        )

    host_settings.public_base_url = ""
    with pytest.raises(ValueError, match="link must be a path or an absolute URL on this site"):
        await notify_in_worker(
            recipients=["u1"], kind=KIND, title="Cleared", link="https://new.example/r/2"
        )
    ids_rel = await notify_in_worker(recipients=["u1"], kind=KIND, title="Rel", link="/r/2")
    assert len(ids_rel) == 1


@pytest.mark.unbound_tenant
async def test_headless_backoff_respects_db_email_disabled(sf, captured_tasks):
    async with sf() as db:
        conn = await db.connection()
        await conn.run_sync(lambda sync_conn: Setting.__table__.create(sync_conn, checkfirst=True))
        db.add(Setting(key=f"{constants.PACKAGE}.email_enabled", value="false", value_type="bool"))
        await db.commit()

    ids = await notify_in_worker(recipients=["u1"], kind=KIND, title="Quiet", link="/items/9")
    assert len(ids) == 1
    assert await _all_notifications(sf) == [("default", "u1", "/items/9")]
    assert await _all_deliveries(sf) == []
    assert captured_tasks.calls == []


@pytest.mark.unbound_tenant
async def test_commit_emits_realtime_broadcasts_and_failure_emits_nothing(
    sf, captured_tasks, monkeypatch
):
    broadcasts: list[tuple[str, dict[str, object]]] = []

    def capture_broadcast(channel: str, **kwargs: object) -> None:
        broadcasts.append((channel, kwargs))

    monkeypatch.setattr(live, "broadcast_sync", capture_broadcast)
    monkeypatch.setattr(
        sync_db,
        "engine_tenancy",
        lambda: SimpleNamespace(tenant_strict=True, default_tenant_id="default"),
    )

    ids = await notify_in_worker(
        tenant_id="acme",
        recipients=["u1", "u2"],
        kind=KIND,
        title="Live",
        link="/runs/5",
    )
    assert len(ids) == 2
    assert sorted((c, b["key"], b["tenant_id"]) for c, b in broadcasts) == [
        (constants.CHANNEL_NAME, "u1", "acme"),
        (constants.CHANNEL_NAME, "u2", "acme"),
    ]
    assert len(captured_tasks.calls) == 1

    broadcasts.clear()
    captured_tasks.calls.clear()

    @asynccontextmanager
    async def failing_session():
        async with sf() as db:

            async def boom() -> None:
                await db.rollback()
                raise RuntimeError("commit failed")

            monkeypatch.setattr(db, "commit", boom)
            yield db

    monkeypatch.setattr(worker, "worker_session_factory", lambda: failing_session)
    with pytest.raises(RuntimeError, match="commit failed"):
        await notify_in_worker(
            tenant_id="acme",
            recipients=["u3"],
            kind=KIND,
            title="Rollback",
            link="/runs/6",
        )
    assert sorted(await _all_notifications(sf)) == [
        ("acme", "u1", "/runs/5"),
        ("acme", "u2", "/runs/5"),
    ]
    assert sorted(await _all_deliveries(sf)) == [
        ("acme", "u1", "pending"),
        ("acme", "u2", "pending"),
    ]
    assert broadcasts == []
    assert captured_tasks.calls == []
