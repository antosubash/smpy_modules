"""Runtime availability and kind registration for Events' optional notifications integration."""

from __future__ import annotations

import logging
import weakref
from typing import Any

from sm_events.core import constants

__all__ = ["configure_app", "notifications_available", "register_notification_kinds"]

logger = logging.getLogger(__name__)
_app_ref: weakref.ref[Any] | None = None


def configure_app(app: Any | None) -> None:
    """Bind the live FastAPI app (weakref when supported) so unmounted Notifications is detected."""
    global _app_ref
    if app is None:
        _app_ref = None
        return
    try:
        _app_ref = weakref.ref(app)
    except TypeError:
        _app_ref = None


def notifications_available() -> bool:
    """True when ``simple_module_notifications`` is importable and mounted (if an app is booted)."""
    live_app = _app_ref() if _app_ref is not None else None
    if live_app is not None:
        modules = getattr(getattr(live_app.state, "sm", None), "modules", None)
        if modules is not None and not any(
            getattr(getattr(m, "meta", None), "name", None) == constants.MODULE_NOTIFICATIONS
            for m in modules
        ):
            return False
    try:
        from sm_notifications.contracts import notify as _notify  # noqa: F401
    except ImportError:
        return False
    return True


def register_notification_kinds() -> bool:
    """Register event notification kinds when ``sm_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return False
    try:
        for key, label_key, label, digestible in constants.NOTIF_KIND_SPECS:
            register_kind(
                NotificationKind(key=key, label_key=label_key, label=label, digestible=digestible)
            )
    except Exception as exc:
        logger.warning(
            "events.notifications: failed to register notification kinds (%s)", type(exc).__name__
        )
        return False
    return True
