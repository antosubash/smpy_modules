from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from simple_module_core.access.tenancy import TenancyMode
from simple_module_db import current_tenant_id
from sm_realtime.contracts import (
    ChannelSpec,
    TenantUnbound,
    broadcast,
    broadcast_sync,
    register_channel,
)
from sm_realtime.contracts.testing import capture_broadcasts
from sm_realtime.core import tenancy
from sm_realtime.core.constants import HEADER_STREAM
from sm_realtime.hub import worker_publisher
from sm_realtime.web.origin import OriginStreamMiddleware, current_origin_stream

CHANNEL = "test.resource"


@pytest.mark.asyncio
async def test_broadcast_without_hub_is_noop(caplog):
    with caplog.at_level("DEBUG"):
        assert await broadcast(CHANNEL) is None
    assert "hub" in caplog.text


@pytest.mark.asyncio
async def test_broadcast_to_others_reads_origin_contextvar():
    origin = "a" * 32
    token = current_origin_stream.set(origin)
    try:
        with capture_broadcasts() as fake:
            await broadcast(CHANNEL, tenant_id="a", only=["resource"])
            await broadcast(CHANNEL, tenant_id="a", to_others=False)
        assert [msg.exclude for msg in fake.messages] == [origin, None]
        assert fake.messages[0].only == ("resource",)
    finally:
        current_origin_stream.reset(token)


def test_resolve_tenant_explicit_bound_single_multi_raises():
    app = FastAPI()
    app.state.sm = SimpleNamespace(
        tenancy=TenancyMode.SINGLE, db=SimpleNamespace(default_tenant_id="install")
    )
    try:
        tenancy.configure_publish_tenancy(app)
        token = current_tenant_id.set("bound")
        try:
            assert tenancy.resolve_publish_tenant("explicit") == "explicit"
            assert tenancy.resolve_publish_tenant(None) == "bound"
        finally:
            current_tenant_id.reset(token)
        assert tenancy.resolve_publish_tenant(None) == "install"
        app.state.sm.tenancy = TenancyMode.MULTI
        tenancy.configure_publish_tenancy(app)
        with pytest.raises(TenantUnbound):
            tenancy.resolve_publish_tenant(None)
    finally:
        tenancy.configure_publish_tenancy(None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "values,expected",
    [
        ([b"a" * 32], "a" * 32),
        ([b"A" * 32], None),
        ([b"a" * 31], None),
        ([b"\xff"], None),
        ([b"a" * 32, b"b" * 32], None),
        ([], None),
    ],
)
async def test_origin_middleware_rejects_malformed_header(values, expected):
    async def app(scope, receive, send):
        assert current_origin_stream.get() == expected

    token = current_origin_stream.set("outer")
    try:
        await OriginStreamMiddleware(app)(
            {
                "type": "http",
                "headers": [(HEADER_STREAM.lower().encode(), value) for value in values],
            },
            AsyncMock(),
            AsyncMock(),
        )
        assert current_origin_stream.get() == "outer"
    finally:
        current_origin_stream.reset(token)


def test_register_channel_rejects_duplicate():
    app = FastAPI()
    spec = ChannelSpec(CHANNEL)
    register_channel(app, spec)
    assert app.state.sm_realtime.channels == {CHANNEL: spec}
    with pytest.raises(ValueError):
        register_channel(app, spec)


def test_broadcast_sync_delegates(monkeypatch):
    messages = []
    monkeypatch.setattr(worker_publisher, "publish_sync", lambda msg: messages.append(msg) or True)
    assert broadcast_sync(CHANNEL, tenant_id="a") is True
    assert messages[0].tenant == "a"
