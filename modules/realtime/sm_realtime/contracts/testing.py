"""Recording replacement for the active realtime hub in tests."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

from sm_realtime.hub import RealtimeMessage

from .broadcast import _replace_hub


class FakeBroadcaster:
    def __init__(self) -> None:
        self.origin = uuid4().hex
        self.messages: list[RealtimeMessage] = []

    async def publish(self, msg: RealtimeMessage) -> None:
        self.messages.append(msg)

    def clear(self) -> None:
        self.messages.clear()

    def for_channel(self, name: str) -> list[RealtimeMessage]:
        return [msg for msg in self.messages if msg.channel == name]


@contextmanager
def capture_broadcasts() -> Iterator[FakeBroadcaster]:
    fake = FakeBroadcaster()
    with _replace_hub(fake):
        yield fake
