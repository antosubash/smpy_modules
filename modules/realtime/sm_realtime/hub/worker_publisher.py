"""Synchronous publishing from Celery workers and eager web tasks."""

import asyncio
import logging
from functools import lru_cache
from os import getpid
from typing import TYPE_CHECKING

from redis import Redis

from sm_realtime.core.tenancy import _worker_host_settings

from .channel_name import worker_channel
from .hub import RealtimeHub
from .message import RealtimeMessage

if TYPE_CHECKING:
    from sm_realtime.contracts.broadcast import _Publisher

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _worker_destination(pid: int) -> tuple[Redis, str] | None:
    # Key by PID so a prefork child resolves its own Redis client and channel.
    url = _worker_host_settings().redis_url
    if not url:
        return None
    channel = worker_channel()
    if channel is None:
        # Exceptions are not cached, so a later job can resolve the identity again.
        raise RuntimeError("Realtime installation identity is unavailable")
    return Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1), channel


def _deliver_on_hub(hub: RealtimeHub, msg: RealtimeMessage) -> None:
    if not hub.closing.is_set():
        hub.deliver_local(msg)


async def _publish_on_replacement(hub: "_Publisher", msg: RealtimeMessage) -> None:
    try:
        await hub.publish(msg)
    except Exception as exc:
        logger.warning("Realtime hub publish failed (%s)", type(exc).__name__)


def _publish_on_hub(
    hub: "_Publisher", loop: asyncio.AbstractEventLoop | None, msg: RealtimeMessage
) -> None:
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None

    if isinstance(hub, RealtimeHub):
        if loop is not None and loop is not running:
            loop.call_soon_threadsafe(_deliver_on_hub, hub, msg)
        else:
            _deliver_on_hub(hub, msg)
    elif loop is not None and loop is not running:
        loop.call_soon_threadsafe(loop.create_task, _publish_on_replacement(hub, msg))
    elif running is not None:
        running.create_task(_publish_on_replacement(hub, msg))
    else:
        asyncio.run(_publish_on_replacement(hub, msg))


def publish_sync(msg: RealtimeMessage) -> bool:
    from sm_realtime.contracts.broadcast import _active_hub, _active_hub_loop

    try:
        if _active_hub is not None:
            _publish_on_hub(_active_hub, _active_hub_loop, msg)
            return True

        destination = _worker_destination(getpid())
        if destination is None:
            logger.debug("Dropping realtime broadcast because Redis is not configured")
            return False
        client, channel = destination
        client.publish(channel, msg.to_wire())
        return True
    except Exception as exc:
        logger.warning("Realtime sync publish failed (%s)", type(exc).__name__)
        return False
