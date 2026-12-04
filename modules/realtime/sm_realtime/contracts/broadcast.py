"""Best-effort realtime publishing and channel registration."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from secrets import randbits
from time import time_ns
from types import SimpleNamespace
from typing import Protocol
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from simple_module_core.access.resources import ResourcePrincipal

from sm_realtime.core.tenancy import TenantUnbound, resolve_publish_tenant
from sm_realtime.hub import RealtimeMessage, worker_publisher
from sm_realtime.web.origin import current_origin_stream

logger = logging.getLogger(__name__)
_worker_origin = uuid4().hex


class _Publisher(Protocol):
    origin: str

    async def publish(self, msg: RealtimeMessage) -> None: ...


_active_hub: _Publisher | None = None
_active_hub_loop: asyncio.AbstractEventLoop | None = None


def set_active_hub(hub: _Publisher | None) -> None:
    global _active_hub, _active_hub_loop
    _active_hub = hub
    _active_hub_loop = None
    if hub is not None:
        with suppress(RuntimeError):
            _active_hub_loop = asyncio.get_running_loop()


@contextmanager
def _replace_hub(hub: _Publisher) -> Iterator[None]:
    global _active_hub, _active_hub_loop
    previous, previous_loop = _active_hub, _active_hub_loop
    set_active_hub(hub)
    try:
        yield
    finally:
        _active_hub, _active_hub_loop = previous, previous_loop


def _message_id() -> str:
    # UUIDv7 layout, including on Python 3.12 where uuid.uuid7 is unavailable.
    timestamp_ms = time_ns() // 1_000_000
    bits = (timestamp_ms << 80) | (7 << 76) | (randbits(12) << 64) | (2 << 62) | randbits(62)
    return str(UUID(int=bits))


def _message(
    channel: str,
    key: str | None,
    event: str,
    only: Iterable[str],
    to_others: bool,
    tenant_id: str | None,
    origin: str,
) -> RealtimeMessage:
    tenant = resolve_publish_tenant(tenant_id)
    exclude = current_origin_stream.get() if to_others else None
    return RealtimeMessage(channel, key, event, tuple(only), tenant, exclude, origin, _message_id())


async def broadcast(
    channel: str,
    *,
    key: str | None = None,
    event: str = "updated",
    only: Iterable[str] = (),
    to_others: bool = True,
    tenant_id: str | None = None,
) -> None:
    hub = _active_hub
    if hub is None:
        logger.debug("Dropping realtime broadcast because no hub is active")
        return

    try:
        await hub.publish(_message(channel, key, event, only, to_others, tenant_id, hub.origin))
    except TenantUnbound:
        raise
    except Exception:
        logger.exception("Realtime broadcast failed")


def broadcast_sync(
    channel: str,
    *,
    key: str | None = None,
    event: str = "updated",
    only: Iterable[str] = (),
    to_others: bool = True,
    tenant_id: str | None = None,
) -> bool:
    try:
        msg = _message(channel, key, event, only, to_others, tenant_id, _worker_origin)
        return worker_publisher.publish_sync(msg)
    except TenantUnbound:
        raise
    except Exception:
        logger.exception("Realtime sync broadcast failed")
        return False


@dataclass(frozen=True)
class ChannelSpec:
    name: str
    permission: str | None = None
    authorize: Callable[[Request, ResourcePrincipal, str | None], Awaitable[bool]] | None = None


def register_channel(app: FastAPI, spec: ChannelSpec) -> None:
    state = getattr(app.state, "sm_realtime", None)
    if state is None:
        state = app.state.sm_realtime = SimpleNamespace()
    if not hasattr(state, "channels"):
        state.channels = {}

    channels: dict[str, ChannelSpec] = state.channels
    if spec.name in channels:
        raise ValueError(f"Realtime channel already registered: {spec.name}")
    channels[spec.name] = spec
