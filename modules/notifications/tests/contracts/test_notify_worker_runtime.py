"""Regression tests for ``notify_in_worker`` tenancy, settings hydration, and commit hooks."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from background_tasks.core import sync_db
from fastapi import FastAPI
from simple_module_db.queries.stored_settings import Setting
from sm_notifications.contracts import TenantUnbound, _worker, notify_in_worker
from sm_notifications.core import constants, live, worker
from sm_notifications.core import settings as st
from sm_notifications.core.tenancy import TenancyMode
from sm_notifications.module import NotificationsModule
from sqlalchemy import update

from ._worker_helpers import all_deliveries, all_notifications, reset_worker_env, seed_settings

KIND = "demo.worker_runtime"


async def _no_table(_db):
    return None


@pytest.fixture(autouse=True)
def _setup(monkeypatch, sf):
    reset_worker_env(monkeypatch, sf, KIND)
    yield
    st.reset()


@pytest.mark.unbound_tenant
async def test_unconfigured_multi_tenant_env_fails_closed_before_session(monkeypatch):
    monkeypatch.setenv("SM_MULTI_TENANT", "true")
    monkeypatch.setattr(
        worker,
        "worker_session_factory",
        lambda: (_ for _ in ()).throw(AssertionError("session factory must not be called")),
    )
    with pytest.raises(TenantUnbound):
        await notify_in_worker(recipients=["u1"], kind=KIND, title="No tenant")


@pytest.mark.unbound_tenant
async def test_db_only_multi_tenant_setting_fails_closed(sf, captured_tasks):
    await seed_settings(sf, Setting(key="host.multi_tenant", value="true", value_type="bool"))
    with pytest.raises(TenantUnbound):
        await notify_in_worker(recipients=["u1"], kind=KIND, title="DB multi-tenant")
    assert await all_notifications(sf) == []
    assert captured_tasks.calls == []


@pytest.mark.unbound_tenant
async def test_register_settings_does_not_bypass_db_hydration_between_calls(sf, captured_tasks):
    """Real ``NotificationsModule.register_settings`` installs ``_current`` with an empty
    origin; worker calls must still hydrate fresh DB settings on every call."""
    NotificationsModule().register_settings(FastAPI())
    assert st.has_installed_services() is True

    await seed_settings(
        sf,
        Setting(key="host.public_base_url", value="https://worker.example", value_type="string"),
        Setting(key=f"{constants.PACKAGE}.email_enabled", value="true", value_type="bool"),
    )
    ids1 = await notify_in_worker(
        recipients=["u1"], kind=KIND, title="First", link="https://worker.example/orders/1"
    )
    assert len(ids1) == 1
    assert len(captured_tasks.calls) == 1

    async with sf() as db:
        await db.execute(
            update(Setting)
            .where(Setting.key == f"{constants.PACKAGE}.email_enabled")
            .values(value="false")
        )
        await db.execute(
            update(Setting).where(Setting.key == "host.public_base_url").values(value="")
        )
        await db.commit()

    with pytest.raises(ValueError, match="link must be a path or an absolute URL on this site"):
        await notify_in_worker(
            recipients=["u2"], kind=KIND, title="Retired", link="https://worker.example/orders/2"
        )
    ids2 = await notify_in_worker(recipients=["u2"], kind=KIND, title="Second", link="/orders/2")
    assert len(ids2) == 1
    assert await all_deliveries(sf) == [("default", "u1", "pending")]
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
async def test_env_public_base_url_works_without_settings_table(sf, monkeypatch):
    monkeypatch.setattr(_worker, "_override_source", _no_table)
    monkeypatch.setenv("SM_PUBLIC_BASE_URL", "https://env.example")
    ids = await notify_in_worker(
        recipients=["u1"], kind=KIND, title="Env origin", link="https://env.example/orders/3"
    )
    assert len(ids) == 1
    with pytest.raises(ValueError, match="link must be a path or an absolute URL on this site"):
        await notify_in_worker(
            recipients=["u1"], kind=KIND, title="Wrong", link="https://other.example/orders/3"
        )


@pytest.mark.unbound_tenant
async def test_invalid_env_public_base_url_still_allows_relative_link(sf, monkeypatch):
    monkeypatch.setattr(_worker, "_override_source", _no_table)
    monkeypatch.setenv("SM_MULTI_TENANT", "false")
    monkeypatch.setenv("SM_PUBLIC_BASE_URL", "not-a-valid-url")
    ids = await notify_in_worker(recipients=["u1"], kind=KIND, title="Relative", link="/orders/11")
    assert len(ids) == 1
    assert await all_notifications(sf) == [("default", "u1", "/orders/11")]


@pytest.mark.unbound_tenant
async def test_cleared_env_public_base_url_does_not_revive_installed_origin(sf, monkeypatch):
    monkeypatch.setattr(_worker, "_override_source", _no_table)
    st.install(
        st.NotificationsServices(
            settings=st.NotificationsSettings(), public_origin="https://stale.example"
        )
    )
    monkeypatch.setenv("SM_PUBLIC_BASE_URL", "")
    with pytest.raises(ValueError, match="link must be a path or an absolute URL on this site"):
        await notify_in_worker(
            recipients=["u1"], kind=KIND, title="Cleared", link="https://stale.example/orders/14"
        )
    ids = await notify_in_worker(recipients=["u1"], kind=KIND, title="Rel", link="/orders/14")
    assert len(ids) == 1


@pytest.mark.unbound_tenant
@pytest.mark.parametrize(
    ("tenancy_val", "tenancy_type", "email_val", "email_type"),
    [
        ("maybe", "bool", "maybe", "bool"),
        ("null", "json", "2", "int"),
    ],
)
async def test_malformed_stored_multi_tenant_and_email_enabled_fail_closed(
    sf, captured_tasks, tenancy_val, tenancy_type, email_val, email_type
):
    await seed_settings(
        sf,
        Setting(key="host.multi_tenant", value=tenancy_val, value_type=tenancy_type),
        Setting(key=f"{constants.PACKAGE}.email_enabled", value=email_val, value_type=email_type),
    )
    with pytest.raises(TenantUnbound):
        await notify_in_worker(recipients=["u1"], kind=KIND, title="Bad tenancy")
    assert await all_notifications(sf) == []

    ids = await notify_in_worker(
        tenant_id="acme", recipients=["u1"], kind=KIND, title="Bad email flag", link="/orders/12"
    )
    assert len(ids) == 1
    assert await all_notifications(sf) == [("acme", "u1", "/orders/12")]
    assert await all_deliveries(sf) == []
    assert captured_tasks.calls == []


@pytest.mark.unbound_tenant
async def test_empty_settings_table_does_not_trust_stale_installed_origin(sf):
    await seed_settings(sf)
    st.install(
        st.NotificationsServices(
            settings=st.NotificationsSettings(), public_origin="https://stale.example"
        )
    )
    with pytest.raises(ValueError, match="link must be a path or an absolute URL on this site"):
        await notify_in_worker(
            recipients=["u1"], kind=KIND, title="Stale", link="https://stale.example/orders/13"
        )
    ids = await notify_in_worker(recipients=["u1"], kind=KIND, title="Rel", link="/orders/13")
    assert len(ids) == 1


@pytest.mark.unbound_tenant
async def test_failed_notifications_settings_read_suppresses_email(sf, captured_tasks, monkeypatch):
    async def boom(_store):
        raise RuntimeError("settings read failed")

    monkeypatch.setattr(_worker, "_hydrate_notifications_settings", boom)
    ids = await notify_in_worker(recipients=["u1"], kind=KIND, title="Quiet", link="/items/9")
    assert len(ids) == 1
    assert await all_notifications(sf) == [("default", "u1", "/items/9")]
    assert await all_deliveries(sf) == []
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
        "worker_tenancy",
        lambda: SimpleNamespace(multi_tenant=True, default_tenant="default"),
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
    assert sorted(await all_notifications(sf)) == [
        ("acme", "u1", "/runs/5"),
        ("acme", "u2", "/runs/5"),
    ]
    assert sorted(await all_deliveries(sf)) == [
        ("acme", "u1", "pending"),
        ("acme", "u2", "pending"),
    ]
    assert broadcasts == []
    assert captured_tasks.calls == []
