import asyncio
from contextlib import aclosing

from sm_realtime.hub.hub import RealtimeHub
from sm_realtime.hub.message import RealtimeMessage
from tests.web.test_events import ManualTimer, open_events


async def test_slow_heartbeat_does_not_starve_invalidations():
    timer = ManualTimer()
    hub = RealtimeHub()
    async with aclosing(open_events(hub, timer)) as events:
        await anext(events)
        heartbeat = asyncio.create_task(anext(events))
        await timer.advance(15)
        assert await asyncio.wait_for(heartbeat, 1) == ": ping\n\n"

        # The heartbeat takes longer than its interval to reach the client.
        await hub.publish(
            RealtimeMessage("records", None, "updated", (), "t1", None, hub.origin, "test-id")
        )
        timer.now += 16
        assert (await asyncio.wait_for(anext(events), 1)).startswith(
            "id: test-id\nevent: invalidate\n"
        )
