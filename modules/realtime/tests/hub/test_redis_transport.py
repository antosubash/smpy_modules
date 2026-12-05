import asyncio
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import pytest_asyncio
from fastapi import FastAPI
from redis import Redis
from redis.exceptions import TimeoutError
from simple_module_core.web.health import HealthStatus
from sm_realtime.contracts import broadcast_sync
from sm_realtime.contracts.broadcast import set_active_hub
from sm_realtime.core import tenancy
from sm_realtime.hub import RealtimeHub, RealtimeMessage, worker_publisher
from sm_realtime.hub.hub import topic
from tests.support.fake_redis import FakeBroker

CHANNEL = "test.resource"
URL = "redis://example.invalid"
WIRE_CHANNEL = "test.realtime"


def message(origin="sender"):
    return RealtimeMessage(CHANNEL, "1", "updated", ("resource",), "a", None, origin, "msg")


def stream(hub, tenant="a"):
    return hub.open_stream("user", tenant, {topic(tenant, CHANNEL, "1")})


@pytest_asyncio.fixture
async def linked_hubs():
    from sm_realtime.hub.redis_transport import RedisTransport

    broker = FakeBroker()
    hubs = [RealtimeHub(origin) for origin in ("sender", "receiver")]
    transports = [
        RedisTransport(URL, WIRE_CHANNEL, hub, client_factory=broker.client, backoff=(0, 0))
        for hub in hubs
    ]
    try:
        subscriptions = []
        for hub, transport in zip(hubs, transports, strict=True):
            hub.transport = transport
            await transport.start()
            subscriptions.append(await broker.subscribed())
        yield broker, hubs, transports, subscriptions
    finally:
        for transport in transports:
            await transport.stop()


@pytest.mark.asyncio
async def test_publish_then_listener_delivers_to_other_hub(linked_hubs):
    _, (sender, receiver), _, subscriptions = linked_hubs
    local, remote = stream(sender), stream(receiver)
    await sender.publish(message())
    for subscription in subscriptions:
        await subscription.drained()
    assert local.queue.get_nowait() == message()
    assert remote.queue.get_nowait() == message()
    assert local.queue.empty()
    assert remote.queue.empty()


@pytest.mark.asyncio
async def test_tenant_carried_over_redis(linked_hubs):
    _, (sender, receiver), _, (_, subscription) = linked_hubs
    matching, other = stream(receiver), stream(receiver, "b")
    await sender.publish(message())
    await subscription.drained()
    assert matching.queue.get_nowait().tenant == "a"
    assert other.queue.empty()


@pytest.mark.asyncio
async def test_malformed_wire_ignored(linked_hubs, caplog):
    _, (_, receiver), (transport, _), _ = linked_hubs
    remote = stream(receiver)
    await transport.publish("not json")
    await transport.publish(message().to_wire())
    assert await asyncio.wait_for(remote.queue.get(), 2) == message()
    assert remote.queue.empty()
    assert "malformed" in caplog.text.lower()


@pytest.mark.asyncio
async def test_publish_error_swallowed(linked_hubs, caplog):
    broker, (sender, receiver), _, _ = linked_hubs
    local, remote = stream(sender), stream(receiver)
    broker.publish_error = True
    await sender.publish(message())
    assert local.queue.get_nowait() == message()
    assert remote.queue.empty()
    assert "publish" in caplog.text.lower()


@pytest.mark.asyncio
async def test_listener_reconnects_after_error(linked_hubs):
    broker, (sender, receiver), _, (_, subscription) = linked_hubs
    remote = stream(receiver)
    subscription.disconnect()
    await broker.subscribed()
    await sender.publish(message())
    assert await asyncio.wait_for(remote.queue.get(), 2) == message()


@pytest.mark.asyncio
async def test_redis_health_check_is_on_demand(linked_hubs):
    from sm_realtime.hub.redis_transport import redis_health_check

    _, _, (transport, _), _ = linked_hubs
    check = redis_health_check(lambda: transport)
    assert (check.name, check.module, check.probe) == ("realtime.redis", "realtime", False)
    assert (await check.check()).status == HealthStatus.HEALTHY


async def test_web_and_worker_share_the_installation_channel(monkeypatch):
    from sm_realtime.hub import channel_name
    from sm_realtime.hub.channel_name import realtime_channel, web_channel, worker_channel

    async def ensure(url):
        assert url == "sqlite:///x.db"
        return "install-1"

    monkeypatch.setattr(channel_name, "ensure_installation_id", ensure)
    monkeypatch.setattr(channel_name, "load_installation_id", lambda url: "install-1")
    monkeypatch.setattr(
        channel_name,
        "_worker_host_settings",
        lambda: SimpleNamespace(database_url="sqlite:///x.db"),
    )
    app = FastAPI()
    app.state.sm = SimpleNamespace(settings=SimpleNamespace(database_url="sqlite:///x.db"))
    assert await web_channel(app) == worker_channel() == "sm.realtime.install-1"
    assert realtime_channel(None) is None


async def test_channel_is_unavailable_without_installation_identity(monkeypatch):
    from sm_realtime.hub import channel_name

    async def missing(url):
        raise RuntimeError("no settings table")

    monkeypatch.setattr(channel_name, "ensure_installation_id", missing)
    app = FastAPI()
    app.state.sm = SimpleNamespace(settings=SimpleNamespace(database_url="sqlite://"))
    assert await channel_name.web_channel(app) is None


async def test_subscription_acknowledgements_do_not_reset_backoff(monkeypatch):
    from sm_realtime.hub import redis_transport

    delays = asyncio.Queue()
    broker = FakeBroker()
    transport = redis_transport.RedisTransport(
        URL, WIRE_CHANNEL, RealtimeHub(), client_factory=broker.client
    )
    monkeypatch.setattr(
        redis_transport,
        "asyncio",
        SimpleNamespace(
            create_task=asyncio.create_task,
            sleep=delays.put,
            timeout=asyncio.timeout,
            CancelledError=asyncio.CancelledError,
        ),
    )
    await transport.start()
    try:
        for expected in (1, 2, 4):
            subscription = await broker.subscribed()
            subscription.messages.put_nowait({"type": "subscribe", "data": 1})
            subscription.disconnect()
            assert await asyncio.wait_for(delays.get(), 1) == expected
    finally:
        await transport.stop()


@pytest.fixture
def host_settings(monkeypatch):
    settings = SimpleNamespace(redis_url=None, multi_tenant=False, default_tenant="install")
    merge = Mock(return_value=settings)
    monkeypatch.setattr(tenancy, "merge_host_settings", merge)
    cache = getattr(tenancy, "_worker_host_settings", None)
    if cache is not None:
        cache.cache_clear()
    destination = getattr(worker_publisher, "_worker_destination", None)
    if destination is not None:
        destination.cache_clear()
    yield settings, merge
    if cache is not None:
        cache.cache_clear()
    if destination is not None:
        destination.cache_clear()


def test_publish_sync_no_url_returns_false(host_settings, caplog):
    with caplog.at_level("DEBUG"):
        assert worker_publisher.publish_sync(message()) is False
    assert "redis" in caplog.text.lower()
    host_settings[1].assert_called_once_with()


def test_publish_sync_timeout_swallowed(monkeypatch, host_settings, caplog):
    host_settings[0].redis_url = URL
    client = Mock()
    client.publish.side_effect = TimeoutError("deadline")
    factory = Mock(return_value=client)
    monkeypatch.setattr(Redis, "from_url", factory)
    monkeypatch.setattr(worker_publisher, "worker_channel", lambda: WIRE_CHANNEL, raising=False)
    assert worker_publisher.publish_sync(message()) is False
    factory.assert_called_once_with(URL, socket_connect_timeout=1, socket_timeout=1)
    client.publish.assert_called_once_with(WIRE_CHANNEL, message().to_wire())
    assert "publish" in caplog.text.lower()


def test_worker_publish_waits_for_installation_identity(monkeypatch, host_settings):
    host_settings[0].redis_url = URL
    client = Mock()
    monkeypatch.setattr(Redis, "from_url", Mock(return_value=client))
    monkeypatch.setattr(worker_publisher, "worker_channel", Mock(side_effect=[None, WIRE_CHANNEL]))

    assert worker_publisher.publish_sync(message()) is False
    client.publish.assert_not_called()
    assert worker_publisher.publish_sync(message()) is True
    client.publish.assert_called_once_with(WIRE_CHANNEL, message().to_wire())


def test_worker_broadcasts_share_cached_host_settings(monkeypatch, host_settings):
    host_settings[0].redis_url = URL
    client = Mock()
    monkeypatch.setattr(Redis, "from_url", Mock(return_value=client))
    monkeypatch.setattr(worker_publisher, "worker_channel", lambda: WIRE_CHANNEL, raising=False)
    assert broadcast_sync(CHANNEL)
    assert broadcast_sync(CHANNEL)
    host_settings[1].assert_called_once_with()
    assert [
        RealtimeMessage.from_wire(call.args[1]).tenant for call in client.publish.call_args_list
    ] == [
        "install",
        "install",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("from_thread", [False, True])
async def test_publish_sync_uses_local_hub_when_active(from_thread):
    hub = RealtimeHub()
    local = stream(hub)
    set_active_hub(hub)
    try:
        if from_thread:
            results = []
            thread = Thread(target=lambda: results.append(worker_publisher.publish_sync(message())))
            thread.start()
            thread.join(timeout=2)
            assert results == [True]
        else:
            assert worker_publisher.publish_sync(message())
        assert await asyncio.wait_for(local.queue.get(), 2) == message()
    finally:
        set_active_hub(None)
