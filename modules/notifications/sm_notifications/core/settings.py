"""DB-backed settings and the module-scoped state container for ``sm_notifications``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import Field
from simple_module_core.settings.settings_base import DbBackedSettings
from simple_module_core.settings.stored_settings import parse_stored_value
from simple_module_db.queries.stored_settings import (
    SCOPE_TENANT,
    Setting,
    settings_table_exists,
)
from sqlalchemy import select

from sm_notifications.core import constants
from sm_notifications.core.sealed_secret import SealedSecret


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
        description=(
            "Most immediate notifications per channel one user gets per hour "
            "(extra emails fall to the digest; extra push deliveries are skipped)."
        ),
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
    push_enabled: bool = Field(
        default=False,
        description="Deliver notifications via Web Push (VAPID) as well as in the inbox.",
    )
    vapid_public_key: str = Field(
        default="",
        description="VAPID application server public key (base64url uncompressed P-256 point).",
    )
    vapid_private_key: SealedSecret = Field(
        default="",
        description="VAPID private key (base64url raw P-256 scalar or PEM). Stored encrypted.",
    )
    vapid_subject: str = Field(
        default="",
        description="VAPID contact URI (mailto:... or https://...).",
    )


def push_configured(settings: NotificationsSettings) -> bool:
    """Whether Web Push is enabled and has a VAPID key pair and contact subject."""
    return bool(
        settings.push_enabled
        and settings.vapid_public_key.strip()
        and (settings.vapid_private_key or "").strip()
        and settings.vapid_subject.strip()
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


def current_origin() -> str:
    """The installed host's public origin, or ``""``."""
    if _live_app is not None:
        return origin_of(_live_app)
    return _current.public_origin if _current is not None else ""


def current_settings(app: Any | None = None) -> NotificationsSettings:
    """Return the hydrated settings for ``app`` or the installed host."""
    target = app if app is not None else _live_app
    if target is not None:
        services = getattr(target.state, constants.PACKAGE, None)
        if isinstance(services, NotificationsServices):
            return services.settings
    if _current is not None:
        return _current.settings
    return NotificationsSettings()


async def tenant_immediate_per_hour(db: Any, tenant_id: str, default: int) -> int:
    """Per-tenant override for ``immediate_per_hour`` (``SCOPE_TENANT``), else ``default``."""
    if not await settings_table_exists(db):
        return default
    row = (
        await db.execute(
            select(Setting.value, Setting.value_type).where(
                Setting.scope == SCOPE_TENANT,
                Setting.scope_id == tenant_id,
                Setting.key == f"{constants.PACKAGE}.immediate_per_hour",
            )
        )
    ).first()
    if row is None:
        return default
    try:
        parsed = parse_stored_value(row[0], row[1])
    except ValueError:
        return default
    if isinstance(parsed, int) and not isinstance(parsed, bool) and parsed >= 1:
        return parsed
    return default
