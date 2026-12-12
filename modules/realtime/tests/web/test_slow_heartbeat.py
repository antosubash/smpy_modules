import asyncio
from contextlib import aclosing

import pytest
from sm_realtime.hub.hub import RealtimeHub
from sm_realtime.hub.message import RealtimeMessage
from tests.support.web import ManualTimer, open_events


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


async def test_slow_distributed_heartbeat_does_not_starve_queued_events():
    now = 0.0
    hub = RealtimeHub()
    stream = hub.open_stream("u1", "t1", set())

    async def renew() -> bool:
        nonlocal now
        now += 2.0
        return True

    from sm_realtime.web.sse import stream_events

    events = stream_events(
        stream,
        heartbeat=5,
        max_age=90,
        reconnected=False,
        granted=[],
        denied=[],
        clock=lambda: now,
        on_heartbeat=renew,
    )
    async with aclosing(events):
        await anext(events)
        stream.queue.put_nowait(("resync",))
        now += 5.0
        assert await asyncio.wait_for(anext(events), 1) == ": ping\n\n"
        # Even if sending the ping took 4s (total refresh + send = 6s > 5s heartbeat),
        # the queued resync event is delivered next rather than starved by another ping.
        now += 4.0
        assert await asyncio.wait_for(anext(events), 1) == "event: resync\ndata: {}\n\n"


@pytest.mark.parametrize("distributed", [False, True])
async def test_revocation_during_ping_suppresses_retained_and_queued_events(distributed):
    now = 0.0
    hub = RealtimeHub()
    stream = hub.open_stream("u1", "t1", set())

    async def renew() -> bool:
        return True

    from sm_realtime.web.sse import stream_events

    events = stream_events(
        stream,
        heartbeat=5,
        max_age=90,
        reconnected=False,
        granted=[],
        denied=[],
        clock=lambda: now,
        on_heartbeat=renew if distributed else None,
    )
    async with aclosing(events):
        await anext(events)
        # Queue an event and advance past heartbeat so ping runs with item pending.
        stream.queue.put_nowait(("resync",))
        now += 5.0
        assert await asyncio.wait_for(anext(events), 1) == ": ping\n\n"
        # Revoke while the ping send is in flight; next frame MUST be bye, not resync.
        hub.revoke("u1", "revoked")
        assert (
            await asyncio.wait_for(anext(events), 1) == 'event: bye\ndata: {"reason":"revoked"}\n\n'
        )
        assert await anext(events, None) is None


async def test_slow_refresh_crossing_expiry_emits_expired_without_ping():
    from sm_realtime.web.sse import stream_events

    now = 0.0
    hub = RealtimeHub()
    stream = hub.open_stream("u1", "t1", set())

    async def slow_renew() -> bool:
        nonlocal now
        now = 61.0
        return True

    events = stream_events(
        stream,
        heartbeat=55,
        max_age=60,
        reconnected=False,
        granted=[],
        denied=[],
        clock=lambda: now,
        on_heartbeat=slow_renew,
    )
    async with aclosing(events):
        await anext(events)
        now = 55.0
        assert (
            await asyncio.wait_for(anext(events), 1) == 'event: bye\ndata: {"reason":"expired"}\n\n'
        )
        assert await anext(events, None) is None
