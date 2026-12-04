"""DB-backed settings and application state for realtime."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from fastapi import FastAPI
from pydantic import Field
from simple_module_core.settings.settings_base import DbBackedSettings

from sm_realtime.core import constants
from sm_realtime.web.caps import StreamCaps

if TYPE_CHECKING:
    from sm_realtime.contracts import ChannelSpec
    from sm_realtime.hub.hub import RealtimeHub
    from sm_realtime.hub.redis_transport import RedisTransport


class RealtimeSettings(DbBackedSettings):
    """Settings stored in the shared settings database."""

    enabled: bool = Field(
        default=True,
        description="Enable realtime invalidation streams.",
        json_schema_extra={"requires_restart": True},
    )
    heartbeat_seconds: int = Field(
        default=15, ge=5, le=60, description="Seconds between heartbeats."
    )
    max_stream_seconds: int = Field(
        default=900, ge=60, le=3600, description="Base stream lifetime in seconds."
    )
    max_streams_per_user: int = Field(
        default=5, ge=1, description="Concurrent streams per user on this replica."
    )
    max_streams_per_tenant: int = Field(
        default=500, ge=1, description="Concurrent streams per tenant on this replica."
    )
    max_streams_per_ip: int = Field(
        default=20, ge=1, description="Concurrent streams per IP on this replica."
    )
    client_throttle_ms: int = Field(
        default=1000, ge=100, le=10000, description="Client reload throttle in milliseconds."
    )


@dataclass
class RealtimeServices:
    settings: RealtimeSettings
    hub: RealtimeHub | None = None
    channels: dict[str, ChannelSpec] = field(default_factory=dict)
    caps: StreamCaps = field(default_factory=StreamCaps)
    transport: RedisTransport | None = None
    uninstall_exit_hook: Callable[[], None] | None = None
    pings: dict[str, int] = field(default_factory=dict)


_current: RealtimeServices | None = None


def install(services: RealtimeServices) -> RealtimeServices:
    """Record the host services for callers without an app reference."""
    global _current
    _current = services
    return services


def reset() -> None:
    """Drop the installed services."""
    global _current
    _current = None


def get_app_services(app: FastAPI) -> RealtimeServices:
    """Return the app's services, creating a container if absent."""
    existing = getattr(app.state, constants.PACKAGE, None)
    if isinstance(existing, RealtimeServices):
        return existing
    created = RealtimeServices(settings=current_settings())
    setattr(app.state, constants.PACKAGE, created)
    return created


def current_settings(app: FastAPI | None = None) -> RealtimeSettings:
    """Return the app's settings or fall back to the installed host defaults."""
    if app is not None:
        services = getattr(app.state, constants.PACKAGE, None)
        if isinstance(services, RealtimeServices):
            return services.settings
    if _current is not None:
        return _current.settings
    return RealtimeSettings()
