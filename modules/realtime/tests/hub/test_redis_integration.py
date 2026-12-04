import asyncio
import os

import pytest
from redis.asyncio import Redis
from sm_realtime.hub import RealtimeHub, RealtimeMessage
from sm_realtime.hub.hub import topic

REDIS_URL = os.environ.get("SM_REDIS_URL")


@pytest.mark.asyncio
@pytest.mark.skipif(not REDIS_URL, reason="SM_REDIS_URL is required for Redis integration")
async def test_redis_round_trip():
    from sm_realtime.hub.redis_transport import RedisTransport

    channel = f"sm.realtime.test.{os.environ.get('PYTEST_XDIST_WORKER', 'main')}"
    sender, receiver = RealtimeHub(), RealtimeHub()
    transport = RedisTransport(REDIS_URL, channel, receiver)
    stream = receiver.open_stream("user", "a", "ip", {topic("a", "test.resource", None)})
    msg = RealtimeMessage("test.resource", None, "updated", (), "a", None, sender.origin, "msg")

    await transport.start()
    try:
        async with Redis.from_url(REDIS_URL) as client:
            async with asyncio.timeout(5):
                while not (await client.pubsub_numsub(channel))[0][1]:
                    pass
                await client.publish(channel, msg.to_wire())
                assert await stream.queue.get() == msg
    finally:
        await transport.stop()
