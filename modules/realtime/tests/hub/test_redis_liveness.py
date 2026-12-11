import asyncio

import pytest
from sm_realtime.hub import RealtimeHub, redis_transport
from sm_realtime.hub.redis_transport import RedisTransport
from tests.support.fake_redis import FakeBroker

LIVENESS = 0.02


def transport(broker):
    return RedisTransport(
        "redis://fake",
        "test.realtime",
        RealtimeHub(),
        client_factory=broker.client,
        backoff=(0, 0),
        liveness=LIVENESS,
    )


@pytest.mark.asyncio
async def test_idle_subscription_that_answers_pings_stays_subscribed():
    broker = FakeBroker()
    redis = transport(broker)
    await redis.start()
    try:
        subscription = await broker.subscribed()
        await asyncio.sleep(LIVENESS * 10)
        assert subscription.pings >= 3
        assert broker.subscriptions.empty()
    finally:
        await redis.stop()


@pytest.mark.asyncio
async def test_stalled_subscription_reconnects():
    broker = FakeBroker()
    redis = transport(broker)
    await redis.start()
    try:
        stalled = await broker.subscribed()
        stalled.stalled = True
        fresh = await broker.subscribed()
        assert fresh is not stalled
        assert stalled.pings == 1
    finally:
        await redis.stop()


async def test_stalled_ping_write_reconnects(monkeypatch):
    async def stalled_ping():
        await asyncio.Event().wait()

    monkeypatch.setattr(redis_transport, "_TIMEOUT", LIVENESS)
    broker = FakeBroker()
    redis = transport(broker)
    await redis.start()
    try:
        stalled = await broker.subscribed()
        monkeypatch.setattr(stalled, "ping", stalled_ping)
        assert await broker.subscribed() is not stalled
    finally:
        await redis.stop()
