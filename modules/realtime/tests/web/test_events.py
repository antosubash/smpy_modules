import asyncio
import json
from contextlib import aclosing, suppress

from sm_realtime.hub.hub import RealtimeHub
from sm_realtime.hub.message import RealtimeMessage
from tests.support.web import ManualTimer, open_events


async def test_invalidate_frame_format():
    hub = RealtimeHub()
    async with aclosing(open_events(hub, ManualTimer())) as events:
        await anext(events)
        message = RealtimeMessage(
            "records", "1", "updated", ("rows",), "t1", None, hub.origin, "test-id"
        )
        await hub.publish(message)
        frame = await asyncio.wait_for(anext(events), 1)
        event_id, event, data = frame.splitlines()[:3]
        assert event_id == "id: test-id"
        assert event == "event: invalidate"
        assert json.loads(data.removeprefix("data: ")) == {
            "channel": "records",
            "key": "1",
            "event": "updated",
            "only": ["rows"],
        }
        assert frame.endswith("\n\n")


async def test_heartbeat_on_timer():
    timer = ManualTimer()
    async with aclosing(open_events(RealtimeHub(), timer)) as events:
        await anext(events)
        frame = asyncio.create_task(anext(events))
        await timer.advance(15)
        assert await asyncio.wait_for(frame, 1) == ": ping\n\n"


async def test_unencodable_event_id_does_not_break_stream():
    hub = RealtimeHub()
    async with aclosing(open_events(hub, ManualTimer())) as events:
        await anext(events)
        await hub.publish(
            RealtimeMessage("records", None, "updated", (), "t1", None, hub.origin, "\ud800")
        )
        frame = await asyncio.wait_for(anext(events), 1)
        assert frame.encode("utf-8").startswith(b"event: invalidate\n")


async def test_lifetime_bye_expired():
    timer = ManualTimer()
    hub = RealtimeHub()
    async with aclosing(open_events(hub, timer)) as events:
        await anext(events)
        for _ in range(59):
            frame = asyncio.create_task(anext(events))
            await timer.advance(15)
            assert await asyncio.wait_for(frame, 1) == ": ping\n\n"
        frame = asyncio.create_task(anext(events))
        await timer.advance(15)
        assert await asyncio.wait_for(frame, 1) == 'event: bye\ndata: {"reason":"expired"}\n\n'
        assert await anext(events, None) is None


async def test_shutdown_bye_and_return():
    hub = RealtimeHub()
    timer = ManualTimer()
    async with aclosing(open_events(hub, timer)) as events:
        await anext(events)
        frame = asyncio.create_task(anext(events))
        await asyncio.wait_for(timer.pending.get(), 1)
        await hub.shutdown()
        assert await asyncio.wait_for(frame, 1) == 'event: bye\ndata: {"reason":"shutdown"}\n\n'
        assert await anext(events, None) is None


async def test_revocation_before_first_body_frame_suppresses_hello():
    hub = RealtimeHub()
    async with aclosing(open_events(hub, ManualTimer())) as events:
        hub.revoke("u1", "revoked")
        assert await anext(events) == 'event: bye\ndata: {"reason":"revoked"}\n\n'
        assert await anext(events, None) is None


async def test_resync_frame():
    hub = RealtimeHub(queue_size=1)
    async with aclosing(open_events(hub, ManualTimer())) as events:
        await anext(events)
        for msg_id in ("1", "2"):
            await hub.publish(
                RealtimeMessage("records", None, "updated", (), "t1", None, hub.origin, msg_id)
            )
        assert await asyncio.wait_for(anext(events), 1) == "event: resync\ndata: {}\n\n"


async def test_cancel_generator_blocked_on_queue():
    hub = RealtimeHub()
    timer = ManualTimer()
    async with aclosing(open_events(hub, timer)) as events:
        await anext(events)
        frame = asyncio.create_task(anext(events))
        await asyncio.wait_for(timer.pending.get(), 1)
        frame.cancel()
        with suppress(asyncio.CancelledError):
            await asyncio.wait_for(frame, 1)
        assert frame.cancelled()


async def test_heartbeat_callback_closes_stream_when_lease_lost():
    from sm_realtime.hub.hub import topic
    from sm_realtime.web.sse import stream_events

    hub = RealtimeHub()
    timer = ManualTimer()
    outcomes = iter((True, False))
    calls = 0

    async def on_heartbeat() -> bool:
        nonlocal calls
        calls += 1
        return next(outcomes)

    stream = hub.open_stream("u1", "t1", {topic("t1", "records", None)})
    events = stream_events(
        stream,
        heartbeat=15,
        max_age=900,
        reconnected=False,
        granted=["records"],
        denied=[],
        clock=timer.clock,
        timer=timer.wait,
        on_heartbeat=on_heartbeat,
    )
    async with aclosing(events):
        await anext(events)
        ping = asyncio.create_task(anext(events))
        await timer.advance(15)
        assert await asyncio.wait_for(ping, 1) == ": ping\n\n"
        assert calls == 1

        bye = asyncio.create_task(anext(events))
        await timer.advance(15)
        assert await asyncio.wait_for(bye, 1) == 'event: bye\ndata: {"reason":"lease_lost"}\n\n'
        assert calls == 2
        assert await anext(events, None) is None
