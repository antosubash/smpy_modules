"""A small Redis pub/sub double with deterministic listener synchronization."""

import asyncio
from collections import defaultdict

from redis.exceptions import ConnectionError


class FakeBroker:
    def __init__(self):
        self.subscribers = defaultdict(set)
        self.subscriptions = asyncio.Queue()
        self.publish_error = False

    def client(self, url):
        return FakeClient(self)

    async def subscribed(self):
        return await asyncio.wait_for(self.subscriptions.get(), 2)


class FakeClient:
    def __init__(self, broker):
        self.broker = broker

    def pubsub(self):
        return FakePubSub(self.broker)

    async def publish(self, channel, data):
        if self.broker.publish_error:
            raise ConnectionError("publish unavailable")
        for subscriber in self.broker.subscribers[channel]:
            subscriber.messages.put_nowait({"type": "message", "data": data})

    async def ping(self):
        return True

    async def aclose(self):
        pass


class FakePubSub:
    def __init__(self, broker):
        self.broker = broker
        self.messages = asyncio.Queue()
        self.channel = None
        self.stalled = False
        self.pings = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        if self.channel is not None:
            self.broker.subscribers[self.channel].remove(self)

    async def subscribe(self, channel):
        self.channel = channel
        self.broker.subscribers[channel].add(self)
        self.broker.subscriptions.put_nowait(self)

    async def get_message(self, timeout=None):
        try:
            message = await asyncio.wait_for(self.messages.get(), timeout)
        except TimeoutError:
            return None
        try:
            if isinstance(message, Exception):
                raise message
            return message
        finally:
            self.messages.task_done()

    async def ping(self):
        self.pings += 1
        if not self.stalled:
            self.messages.put_nowait({"type": "pong", "data": b""})

    def disconnect(self):
        self.messages.put_nowait(ConnectionError("subscriber disconnected"))

    async def drained(self):
        await asyncio.wait_for(self.messages.join(), 2)
