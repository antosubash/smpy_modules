"""SSE framing for an open hub stream."""

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from time import monotonic

from sm_realtime.hub.hub import Stream, StreamItem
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
    delay: float,
    timer: Callable[[float], Awaitable[None]],
) -> StreamItem | None:
    reading = asyncio.create_task(_read_item(stream))
    deadline = asyncio.ensure_future(timer(delay))
    try:
        done, _ = await asyncio.wait((reading, deadline), return_when=asyncio.FIRST_COMPLETED)
        if deadline in done:
            deadline.result()
        return reading.result() if reading in done else None
    finally:
        reading.cancel()
        deadline.cancel()
        await asyncio.gather(reading, deadline, return_exceptions=True)


async def stream_events(
    stream: Stream,
    *,
    heartbeat: float,
    max_age: float,
    reconnected: bool,
    granted: list[str],
    denied: list[str],
    clock: Callable[[], float] = monotonic,
    timer: Callable[[float], Awaitable[None]] = asyncio.sleep,
    on_heartbeat: Callable[[], Awaitable[bool]] | None = None,
    lease_started_at: float | None = None,
) -> AsyncGenerator[str, None]:
    # Sending response headers can suspend after the stream has been registered.
    if stream.closed_reason is not None:
        yield _frame("bye", {"reason": stream.closed_reason})
        return
    start = clock()
    expires = start + max_age
    ping_anchor = (
        lease_started_at if on_heartbeat is not None and lease_started_at is not None else start
    )
    next_ping = ping_anchor + heartbeat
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
        if reason is None and now >= expires:
            reason = "expired"
        if reason is not None:
            yield _frame("bye", {"reason": reason})
            return
        if now >= next_ping:
            if on_heartbeat is not None and not await on_heartbeat():
                yield _frame("bye", {"reason": "lease_lost"})
                return
            post_refresh_reason = stream.closed_reason
            if post_refresh_reason is None and clock() >= expires:
                post_refresh_reason = "expired"
            if post_refresh_reason is not None:
                yield _frame("bye", {"reason": post_refresh_reason})
                return
            refreshed_at = clock()
            yield ": ping\n\n"
            # Recheck closure/expiry after yielding the ping so a revocation
            # arriving during the send suppresses any retained or queued item.
            post_ping_reason = stream.closed_reason
            if post_ping_reason is None and clock() >= expires:
                post_ping_reason = "expired"
            if post_ping_reason is not None:
                yield _frame("bye", {"reason": post_ping_reason})
                return
            # Anchor distributed renewals to the post-refresh clock so slow sends
            # cannot outlive the 3x lease TTL, while draining one queued event if
            # pending so slow heartbeats never starve invalidations or resyncs.
            next_ping = (refreshed_at if on_heartbeat is not None else clock()) + heartbeat
            if on_heartbeat is not None and item is None and not stream.queue.empty():
                item = stream.queue.get_nowait()
                stream.queue.task_done()
            if item is None:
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
        item = await _wait_for_item(stream, min(next_ping, expires) - clock(), timer)
