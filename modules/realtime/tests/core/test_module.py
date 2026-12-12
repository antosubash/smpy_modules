"""Tests for the realtime module's host registration."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from simple_module_core.access.tenancy import TenancyMode
from simple_module_core.web.health import HealthRegistry, HealthStatus
from sm_realtime import module as realtime_module
from sm_realtime.contracts import broadcast, broadcast_sync
from sm_realtime.core.settings import RealtimeSettings, get_app_services
from sm_realtime.hub import redis_transport
from sm_realtime.hub.hub import topic
from sm_realtime.module import RealtimeModule
from tests.support.fake_redis import FakeBroker


def test_meta_and_settings_defaults() -> None:
    meta = RealtimeModule.meta
    assert meta.name == "realtime"
    assert meta.route_prefix == "/api/realtime"
    assert meta.view_prefix == "/realtime"
    assert meta.i18n_audience == "admin"
    assert RealtimeSettings().model_dump() == {
        "enabled": True,
        "heartbeat_seconds": 15,
        "max_stream_seconds": 900,
        "max_streams_per_user": 5,
        "max_streams_per_tenant": 500,
        "max_streams_per_ip": 20,
        "cross_replica_caps": False,
        "client_throttle_ms": 1000,
    }


def test_permissions_registered() -> None:
    registry = SimpleNamespace(add_group=Mock(), map_role=Mock())
    RealtimeModule().register_permissions(registry)

    registry.add_group.assert_called_once_with(
        "realtime", ["realtime.view_diagnostics"], label_key="realtime.permission_group"
    )
    registry.map_role.assert_called_once_with("admin", ["realtime.view_diagnostics"])


@pytest.mark.parametrize(
    ("field", "minimum", "maximum"),
    [
        ("heartbeat_seconds", 5, 60),
        ("max_stream_seconds", 60, 3600),
        ("client_throttle_ms", 100, 10000),
        ("max_streams_per_user", 1, None),
        ("max_streams_per_tenant", 1, None),
        ("max_streams_per_ip", 1, None),
    ],
)
def test_settings_bounds(field, minimum, maximum):
    assert getattr(RealtimeSettings(**{field: minimum}), field) == minimum
    with pytest.raises(ValidationError):
        RealtimeSettings(**{field: minimum - 1})
    if maximum is not None:
        assert getattr(RealtimeSettings(**{field: maximum}), field) == maximum
        with pytest.raises(ValidationError):
            RealtimeSettings(**{field: maximum + 1})


def test_fresh_app_uses_its_own_settings() -> None:
    app = FastAPI()
    RealtimeModule().register_settings(app)
    get_app_services(app).settings.enabled = False

    assert get_app_services(FastAPI()).settings.enabled is True


async def test_missing_installation_identity_keeps_delivery_local(monkeypatch):
    monkeypatch.setattr(realtime_module, "web_channel", AsyncMock(return_value=None))
    app = FastAPI()
    app.state.sm = SimpleNamespace(
        settings=SimpleNamespace(redis_url="redis://fake"),
        health_registry=HealthRegistry(),
        tenancy=TenancyMode.SINGLE,
        db=SimpleNamespace(default_tenant_id="install"),
    )
    module = RealtimeModule()
    await module.on_startup(app)
    try:
        services = get_app_services(app)
        assert services.transport is None
        local = services.hub.open_stream("u1", "install", {topic("install", "records", None)})
        await broadcast("records")
        assert local.queue.get_nowait().event == "updated"
    finally:
        await module.on_shutdown(app)


async def test_redis_lifecycle_and_active_publisher(monkeypatch, caplog):
    broker = FakeBroker()
    monkeypatch.setattr(redis_transport, "_redis_client", broker.client)
    monkeypatch.setattr(realtime_module, "web_channel", AsyncMock(return_value="sm.realtime.test"))
    app = FastAPI()
    health = HealthRegistry()
    app.state.sm = SimpleNamespace(
        settings=SimpleNamespace(redis_url="redis://fake"),
        health_registry=health,
        tenancy=TenancyMode.SINGLE,
        db=SimpleNamespace(default_tenant_id="install"),
    )
    module = RealtimeModule()
    module.register_settings(app)
    await module.on_startup(app)
    try:
        subscription = await broker.subscribed()
        assert subscription.channel == "sm.realtime.test"
        hub = get_app_services(app).hub
        assert hub.transport is get_app_services(app).transport
        (check,) = health.all_checks
        assert check.name == "realtime.redis"
        assert not check.probe
        assert (await check.check()).status == HealthStatus.HEALTHY

        stream = hub.open_stream("u1", "install", {topic("install", "records", None)})
        await broadcast("records", event="async")
        await subscription.drained()
        assert (await asyncio.wait_for(stream.queue.get(), 1)).event == "async"
        assert broadcast_sync("records", event="sync")
        assert (await asyncio.wait_for(stream.queue.get(), 1)).event == "sync"
    finally:
        await module.on_shutdown(app)

    assert stream.closed_reason == "shutdown"
    assert get_app_services(app).hub is None
    assert not broker.subscribers["sm.realtime.test"]
    with caplog.at_level("DEBUG"):
        await broadcast("records")
    assert "no hub is active" in caplog.text
