"""SSE framing and the lifetime of an open hub stream."""

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from time import monotonic

from sm_realtime.hub.hub import RealtimeHub, Stream, StreamItem
from sm_realtime.hub.message import RealtimeMessage


def _frame(event: str, data: dict[str, object], event_id: str | None = None) -> str:
    # IDs from the Redis wire are strings. Don't let an invalid one add SSE fields.
    prefix = (
        f"id: {event_id}\n"
        if event_id is not None
        and event_id.isascii()
        and not any(c in event_id for c in "\r\n\x00")
        else ""
    )
    return f"{prefix}event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


async def _read_item(stream: Stream) -> StreamItem:
    item = await stream.queue.get()
    stream.queue.task_done()
    return item


async def _wait_for_item(
    stream: Stream,
    closing: asyncio.Task[bool],
    delay: float,
    timer: Callable[[float], Awaitable[None]],
) -> StreamItem | None:
    reading = asyncio.create_task(_read_item(stream))
    deadline = asyncio.ensure_future(timer(delay))
    try:
        done, _ = await asyncio.wait(
            (reading, deadline, closing), return_when=asyncio.FIRST_COMPLETED
        )
        if deadline in done:
            deadline.result()
        return reading.result() if reading in done else None
    finally:
        reading.cancel()
        deadline.cancel()
        await asyncio.gather(reading, deadline, return_exceptions=True)


async def stream_events(
    hub: RealtimeHub,
    stream: Stream,
    *,
    heartbeat: float,
    max_age: float,
    reconnected: bool,
    granted: list[str],
    denied: list[str],
    clock: Callable[[], float] = monotonic,
    timer: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> AsyncGenerator[str, None]:
    closing = asyncio.create_task(hub.closing.wait())
    try:
        # Sending response headers can suspend after the stream has been registered.
        if stream.closed_reason is not None:
            yield _frame("bye", {"reason": stream.closed_reason})
            return
        start = clock()
        expires = start + max_age
        next_ping = start + heartbeat
        yield _frame(
            "hello",
            {
                "stream": stream.id,
                "granted": granted,
                "denied": denied,
                "heartbeat": heartbeat,
                "max_age": max_age,
                "reconnected": reconnected,
            },
        )

        item: StreamItem | None = None
        while True:
            now = clock()
            reason = stream.closed_reason
            if reason is None and hub.closing.is_set():
                reason = "shutdown"
            if reason is None and now >= expires:
                reason = "expired"
            if reason is not None:
                yield _frame("bye", {"reason": reason})
                return
            if now >= next_ping:
                yield ": ping\n\n"
                # The send can take longer than the interval. Give queued events
                # a chance to drain before another heartbeat is due.
                next_ping = clock() + heartbeat
                continue
            if isinstance(item, RealtimeMessage):
                yield _frame(
                    "invalidate",
                    {
                        "channel": item.channel,
                        "key": item.key,
                        "event": item.event,
                        "only": item.only,
                    },
                    item.id,
                )
            elif item == ("resync",):
                yield _frame("resync", {})
            item = await _wait_for_item(stream, closing, min(next_ping, expires) - clock(), timer)
    finally:
        closing.cancel()
        hub.close_stream(stream)
        await asyncio.gather(closing, return_exceptions=True)
