import asyncio
import json
from contextlib import aclosing, suppress

from sm_realtime.hub.hub import RealtimeHub, topic
from sm_realtime.hub.message import RealtimeMessage
from sm_realtime.web.sse import stream_events


class ManualTimer:
    def __init__(self):
        self.now = 0.0
        self.pending = asyncio.Queue()

    def clock(self):
        return self.now

    async def wait(self, delay):
        tick = asyncio.Event()
        self.pending.put_nowait((delay, tick))
        await tick.wait()

    async def advance(self, seconds):
        delay, tick = await asyncio.wait_for(self.pending.get(), 1)
        assert delay == seconds
        self.now += seconds
        tick.set()


def open_events(hub, timer):
    stream = hub.open_stream("u1", "t1", "127.0.0.1", {topic("t1", "records", None)})
    return stream_events(
        hub,
        stream,
        heartbeat=15,
        max_age=900,
        reconnected=False,
        granted=["records"],
        denied=[],
        clock=timer.clock,
        timer=timer.wait,
    )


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
        assert hub.count() == 0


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
        assert hub.count() == 0


async def test_revocation_before_first_body_frame_suppresses_hello():
    hub = RealtimeHub()
    async with aclosing(open_events(hub, ManualTimer())) as events:
        hub.revoke("u1", "revoked")
        assert await anext(events) == 'event: bye\ndata: {"reason":"revoked"}\n\n'
        assert await anext(events, None) is None
        assert hub.count() == 0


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
        assert hub.stats() == {"streams": 0, "by_channel": {}}
