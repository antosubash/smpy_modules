"""Best-effort cross-replica delivery over Redis pub/sub."""

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from time import monotonic

from redis.asyncio import Redis
from simple_module_core.web.health import HealthCheck, HealthCheckResult, HealthStatus

from sm_realtime.core.constants import CHECK_REDIS, MODULE_NAME

from .hub import RealtimeHub
from .message import RealtimeMessage

logger = logging.getLogger(__name__)
_TIMEOUT = 1
_LIVENESS_SECONDS = 15.0


def _redis_client(url: str) -> Redis:
    return Redis.from_url(
        url, socket_connect_timeout=_TIMEOUT, socket_keepalive=True, health_check_interval=15
    )


class RedisTransport:
    def __init__(
        self,
        url: str,
        channel: str,
        hub: RealtimeHub,
        *,
        client_factory: Callable[[str], Redis] | None = None,
        backoff: tuple[float, float] = (1, 30),
        liveness: float = _LIVENESS_SECONDS,
    ) -> None:
        self._url = url
        self._channel = channel
        self._hub = hub
        self._client_factory = client_factory or _redis_client
        self._backoff = backoff
        self._liveness = liveness
        self._client: Redis | None = None
        self._listener: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._listener is None:
            self._client = self._client_factory(self._url)
            self._listener = asyncio.create_task(
                self._listen(self._client), name="sm-realtime-listener"
            )

    async def publish(self, wire: str) -> None:
        client = self._client
        if client is None:
            return
        try:
            async with asyncio.timeout(_TIMEOUT):
                await client.publish(self._channel, wire)
        except Exception as exc:
            logger.warning("Realtime Redis publish failed (%s)", type(exc).__name__)

    async def stop(self) -> None:
        listener, client = self._listener, self._client
        if listener is None:
            return
        try:
            listener.cancel()
            with suppress(asyncio.CancelledError):
                await listener
        finally:
            self._client = None
            self._listener = None
            if client is not None:
                await client.aclose()

    async def ping(self) -> bool:
        client = self._client
        if client is None:
            return False
        try:
            async with asyncio.timeout(_TIMEOUT):
                return bool(await client.ping())
        except Exception as exc:
            logger.warning("Realtime Redis ping failed (%s)", type(exc).__name__)
            return False

    async def _listen(self, client: Redis) -> None:
        minimum, maximum = self._backoff
        delay = minimum
        while True:
            subscribed_at: float | None = None
            try:
                async with client.pubsub() as subscription:
                    async with asyncio.timeout(_TIMEOUT):
                        await subscription.subscribe(self._channel)
                    subscribed_at = monotonic()
                    pinged = False
                    while True:
                        # Redis's read timeout excludes internal reconnects and
                        # health-check writes, so bound the full poll as well.
                        async with asyncio.timeout(self._liveness + _TIMEOUT):
                            frame = await subscription.get_message(timeout=self._liveness)
                        if frame is None:
                            if pinged:
                                raise TimeoutError("Redis subscription stopped responding")
                            async with asyncio.timeout(_TIMEOUT):
                                await subscription.ping()
                            pinged = True
                            continue
                        pinged = False
                        if frame["type"] == "message":
                            delay = minimum
                            self._deliver(frame["data"])
            except Exception as exc:
                logger.warning("Realtime Redis listener disconnected (%s)", type(exc).__name__)
            if subscribed_at is not None and monotonic() - subscribed_at >= maximum:
                delay = minimum
            await asyncio.sleep(delay)
            delay = min(delay * 2, maximum)

    def _deliver(self, wire: str | bytes) -> None:
        try:
            message = RealtimeMessage.from_wire(wire)
        except (ValueError, TypeError, RecursionError):
            logger.warning("Ignoring malformed realtime Redis message")
            return
        if message.origin != self._hub.origin:
            self._hub.deliver_local(message)


def redis_health_check(get_transport: Callable[[], RedisTransport | None]) -> HealthCheck:
    async def check() -> HealthCheckResult:
        transport = get_transport()
        if transport is None:
            # A restarted app may run without Redis while this check stays registered.
            return HealthCheckResult(HealthStatus.HEALTHY, "Redis transport not running")
        if await transport.ping():
            return HealthCheckResult(HealthStatus.HEALTHY)
        return HealthCheckResult(HealthStatus.DEGRADED, "Redis ping failed")

    return HealthCheck(name=CHECK_REDIS, check=check, module=MODULE_NAME, probe=False)
