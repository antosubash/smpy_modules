"""DB-backed settings and the module-scoped state container for ``sm_notifications``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import Field
from simple_module_core.settings.settings_base import DbBackedSettings

from sm_notifications.core import constants


class NotificationsSettings(DbBackedSettings):
    """Notification retention and email delivery (stored in the shared settings DB)."""

    retention_days: int = Field(
        default=constants.DEFAULT_RETENTION_DAYS,
        ge=1,
        description="Days a notification is kept before the daily prune deletes it.",
    )
    immediate_per_hour: int = Field(
        default=constants.DEFAULT_IMMEDIATE_PER_HOUR,
        ge=1,
        description="Most immediate emails one user gets per hour; the rest fall to the digest.",
    )
    digest_hour_utc: int = Field(
        default=constants.DEFAULT_DIGEST_HOUR_UTC,
        ge=0,
        le=23,
        description="Hour of day (UTC) the daily digest email is sent.",
    )
    email_enabled: bool = Field(
        default=True,
        description="Deliver notifications by email as well as in the inbox.",
    )


@dataclass
class NotificationsServices:
    """Notifications singletons stored on ``app.state.sm_notifications``."""

    settings: NotificationsSettings
    tenancy: Any = None
    tenant_header: str | None = None
    public_origin: str = ""


_current: NotificationsServices | None = None
_live_app: Any = None


def install(services: NotificationsServices) -> NotificationsServices:
    """Record the host's ``NotificationsServices`` instance and return it."""
    global _current
    _current = services
    return services


def reset() -> None:
    """Drop the installed instance and the live app (tests only)."""
    global _current, _live_app
    _current = None
    _live_app = None


def register_live_app(app: Any) -> None:
    """Record the app this process serves (``on_startup``): an eager task run in this
    process then uses it instead of building a headless one."""
    global _live_app
    _live_app = app


def live_app() -> Any:
    """The app this process started, or ``None`` (a Celery worker never starts one)."""
    return _live_app


def attach_services(app: Any) -> NotificationsServices:
    """``app.state.sm_notifications``, created with defaults if absent; never installed
    process-wide (a headless worker app must not replace the web app's instance)."""
    existing = getattr(app.state, constants.PACKAGE, None)
    if isinstance(existing, NotificationsServices):
        return existing
    created = NotificationsServices(settings=current_settings(), public_origin=origin_of(app))
    setattr(app.state, constants.PACKAGE, created)
    return created


def get_app_services(app: Any) -> NotificationsServices:
    """Return ``app.state.sm_notifications``, creating and installing a default container
    if absent."""
    existing = getattr(app.state, constants.PACKAGE, None)
    if isinstance(existing, NotificationsServices):
        return existing
    return install(attach_services(app))


def origin_of(app: Any) -> str:
    """The host's public origin (``""`` when it has none: links are then paths only)."""
    from simple_module_core.modules.app_state import get_host_services
    from simple_module_hosting.pipeline.public_urls import public_origin

    live = getattr(get_host_services(app), "settings", None)
    settings = (
        live if live is not None else getattr(getattr(app.state, "sm", None), "settings", None)
    )
    return public_origin(settings)


def has_installed_services() -> bool:
    """Whether a host has installed a :class:`NotificationsServices` container."""
    return _current is not None


def installed_tenancy() -> Any:
    """The tenancy mode recorded on the installed container, or ``None``."""
    return _current.tenancy if _current is not None else None


def current_origin() -> str:
    """The installed host's public origin, or ``""``."""
    return _current.public_origin if _current is not None else ""


def current_settings(app: Any | None = None) -> NotificationsSettings:
    """Return the hydrated settings for ``app`` or the installed host."""
    if app is not None:
        services = getattr(app.state, constants.PACKAGE, None)
        if isinstance(services, NotificationsServices):
            return services.settings
    if _current is not None:
        return _current.settings
    return NotificationsSettings()
