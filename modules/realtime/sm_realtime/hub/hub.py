"""In-process fan-out and stream lifecycle."""

import asyncio
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import uuid4

from .message import RealtimeMessage

type StreamItem = RealtimeMessage | tuple[Literal["resync"]] | tuple[Literal["bye"], str]


def topic(tenant: str, channel: str, key: str | None) -> str:
    return f"{tenant}/{channel}/{key or ''}"


class Transport(Protocol):
    async def publish(self, wire: str) -> None: ...


@dataclass(eq=False)
class Stream:
    id: str
    user_id: str
    tenant: str
    ip: str
    topics: frozenset[str]
    queue: asyncio.Queue[StreamItem]
    closed_reason: str | None = None
    _resync_pending: bool = False

    def _clear_queue(self) -> None:
        while not self.queue.empty():
            self.queue.get_nowait()
            self.queue.task_done()

    def _deliver(self, msg: RealtimeMessage) -> None:
        # Keep resync as the sole pending item until the consumer takes it.
        if self._resync_pending and not self.queue.empty():
            return
        self._resync_pending = self.queue.full()
        if self._resync_pending:
            self._clear_queue()
            self.queue.put_nowait(("resync",))
        else:
            self.queue.put_nowait(msg)


class RealtimeHub:
    def __init__(self, origin: str | None = None, queue_size: int = 64) -> None:
        if queue_size < 1:
            raise ValueError("queue_size must be positive")
        self.origin = uuid4().hex if origin is None else origin
        self.queue_size = queue_size
        self.closing = asyncio.Event()
        self.revocation_generation = 0
        self.transport: Transport | None = None
        self._streams: set[Stream] = set()
        self._topics: dict[str, set[Stream]] = defaultdict(set)
        self._unkeyed: dict[tuple[str, str], set[Stream]] = defaultdict(set)

    def open_stream(self, user_id: str, tenant: str, ip: str, topics: set[str]) -> Stream:
        stream = Stream(
            uuid4().hex, user_id, tenant, ip, frozenset(topics), asyncio.Queue(self.queue_size)
        )
        if self.closing.is_set():
            stream.closed_reason = "shutdown"
            stream.queue.put_nowait(("bye", "shutdown"))
            return stream

        self._streams.add(stream)
        for name in stream.topics:
            self._topics[name].add(stream)
            channel, key = self._channel_key(tenant, name)
            if not key:
                self._unkeyed[tenant, channel].add(stream)
        return stream

    @staticmethod
    def _channel_key(tenant: str, name: str) -> tuple[str, str]:
        channel, _, key = name.removeprefix(f"{tenant}/").partition("/")
        return channel, key

    def close_stream(self, stream: Stream) -> None:
        if stream not in self._streams:
            return

        self._streams.remove(stream)
        for name in stream.topics:
            subscribers = self._topics[name]
            subscribers.remove(stream)
            if not subscribers:
                del self._topics[name]

            channel, key = self._channel_key(stream.tenant, name)
            if not key:
                group = (stream.tenant, channel)
                subscribers = self._unkeyed[group]
                subscribers.remove(stream)
                if not subscribers:
                    del self._unkeyed[group]

    async def publish(self, msg: RealtimeMessage) -> None:
        if self.closing.is_set():
            return
        self.deliver_local(msg)
        if self.transport is not None:
            await self.transport.publish(msg.to_wire())

    def deliver_local(self, msg: RealtimeMessage) -> None:
        exact = self._topics.get(topic(msg.tenant, msg.channel, msg.key), set())
        unkeyed = self._unkeyed.get((msg.tenant, msg.channel), set())
        for stream in exact | unkeyed:
            if (
                stream.tenant == msg.tenant
                and stream.id != msg.exclude
                and stream.closed_reason is None
            ):
                stream._deliver(msg)

    def revoke(self, user_id: str | None, reason: str) -> None:
        self.revocation_generation += 1
        for stream in self._streams:
            if (user_id is None or stream.user_id == user_id) and stream.closed_reason is None:
                stream.closed_reason = reason
                stream._clear_queue()
                # Wake a reader blocked on the queue so it can observe closed_reason.
                stream.queue.put_nowait(("bye", reason))

    def close_all(self, reason: str = "shutdown") -> None:
        if self.closing.is_set():
            return
        self.closing.set()
        self.revoke(None, reason)

    async def shutdown(self) -> None:
        self.close_all()

    def stats(self, tenant: str | None = None) -> dict[str, int | dict[str, int]]:
        """Stream counts, restricted to one tenant when ``tenant`` is given."""
        streams = [s for s in self._streams if tenant is None or s.tenant == tenant]
        by_channel: Counter[str] = Counter()
        for stream in streams:
            by_channel.update({self._channel_key(stream.tenant, name)[0] for name in stream.topics})
        return {"streams": len(streams), "by_channel": dict(by_channel)}

    def count(
        self, *, user: str | None = None, tenant: str | None = None, ip: str | None = None
    ) -> int:
        return sum(
            (user is None or stream.user_id == user)
            and (tenant is None or stream.tenant == tenant)
            and (ip is None or stream.ip == ip)
            for stream in self._streams
        )
