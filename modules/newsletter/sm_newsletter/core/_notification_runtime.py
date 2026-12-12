"""Runtime availability, localization, kind registration, and access checks for notifications."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import weakref
from collections.abc import Callable
from functools import cache
from importlib import resources
from typing import Any

from simple_module_db import finalize_session, principal_for
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_newsletter.campaigns.access import caller_roles_from_permissions, can_read_campaign_list
from sm_newsletter.core import constants
from sm_newsletter.core import worker as newsletter_worker
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.models import Campaign

__all__ = [
    "author_can_view_campaign",
    "check_author_access_in_worker",
    "configure_app",
    "localized_text",
    "notification_locale",
    "notifications_available",
    "pause_reason_text",
    "register_notification_kinds",
    "resolve_notification_locale",
]

SessionFactory = Callable[[], AsyncSession]

logger = logging.getLogger(__name__)
_DEFAULT_LOCALE = "en"
_app_ref: weakref.ref[Any] | None = None


def configure_app(app: Any | None) -> None:
    """Bind the live FastAPI app (weakref when supported) for module and locale inspection."""
    global _app_ref
    if app is None:
        _app_ref = None
        return
    try:
        _app_ref = weakref.ref(app)
    except TypeError:
        _app_ref = None


def _worker_modules_enabled() -> list[str] | None:
    try:
        from simple_module_hosting.config.bootstrap_settings import BootstrapSettings

        return BootstrapSettings().modules_enabled
    except Exception:
        return None


def _worker_db_default_locale() -> str | None:
    try:
        from background_tasks.core import sync_db
        from simple_module_hosting.config._preapp_config import (
            apply_host_overrides,
            load_host_overrides,
        )

        overrides = load_host_overrides(sync_db.async_database_url(), strict=False)
        stored = apply_host_overrides(overrides)
        value = stored.get("i18n_default_locale")
        return str(value) if isinstance(value, str) and value.strip() else None
    except Exception:
        return None


def notifications_available() -> bool:
    """True when ``simple_module_notifications`` is importable and enabled for this host."""
    live_app = _app_ref() if _app_ref is not None else None
    if live_app is not None:
        modules = getattr(getattr(live_app.state, "sm", None), "modules", None)
        if modules is not None and not any(
            getattr(getattr(m, "meta", None), "name", None) == constants._MODULE_NOTIFICATIONS
            for m in modules
        ):
            return False
    else:
        enabled = _worker_modules_enabled()
        if enabled is not None:
            allowed = {item.strip().lower() for item in enabled}
            name = constants._MODULE_NOTIFICATIONS.lower()
            if name not in allowed and f"ep:{name}" not in allowed:
                return False
    try:
        from sm_notifications.contracts import notify_in_worker as _notify  # noqa: F401
    except ImportError:
        return False
    return True


def register_notification_kinds() -> bool:
    """Register newsletter notification kinds when ``simple_module_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return False
    try:
        register_kind(
            NotificationKind(
                key=constants.NOTIFICATION_KIND_CAMPAIGN_SENT,
                label_key=constants.NOTIFICATION_LABEL_KEY_CAMPAIGN_SENT,
                label=constants.NOTIFICATION_LABEL_CAMPAIGN_SENT,
            )
        )
        register_kind(
            NotificationKind(
                key=constants.NOTIFICATION_KIND_CAMPAIGN_FAILED,
                label_key=constants.NOTIFICATION_LABEL_KEY_CAMPAIGN_FAILED,
                label=constants.NOTIFICATION_LABEL_CAMPAIGN_FAILED,
            )
        )
    except Exception as exc:
        logger.warning(
            "newsletter.notifications: failed to register notification kinds (%s)",
            type(exc).__name__,
        )
        return False
    return True


@cache
def _supported_locales() -> frozenset[str]:
    folder = resources.files(constants.PACKAGE) / "locales"
    return frozenset(
        entry.name.removesuffix(".json")
        for entry in folder.iterdir()
        if entry.name.endswith(".json")
    )


@cache
def _catalogue(locale: str) -> dict[str, Any]:
    path = resources.files(constants.PACKAGE) / "locales" / f"{locale}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _normalize_locale(raw: str | None) -> str:
    if not raw:
        return _DEFAULT_LOCALE
    cleaned = raw.strip().lower().replace("_", "-")
    supported = _supported_locales()
    if cleaned in supported:
        return cleaned
    primary = cleaned.split("-", 1)[0]
    return primary if primary in supported else _DEFAULT_LOCALE


def notification_locale(locale: str | None = None) -> str:
    """Resolve the active locale synchronously (falls back to ``en``)."""
    if locale:
        return _normalize_locale(locale)
    live_app = _app_ref() if _app_ref is not None else None
    if live_app is not None:
        settings = getattr(getattr(live_app.state, "sm", None), "settings", None)
        app_loc = getattr(settings, "i18n_default_locale", None)
        if app_loc:
            return _normalize_locale(str(app_loc))
    env_loc = os.environ.get("SM_I18N_DEFAULT_LOCALE")
    if env_loc:
        return _normalize_locale(env_loc)
    return _normalize_locale(_worker_db_default_locale())


async def resolve_notification_locale(locale: str | None = None) -> str:
    """Resolve the active locale without blocking the event loop on DB reads."""
    if locale:
        return _normalize_locale(locale)
    live_app = _app_ref() if _app_ref is not None else None
    if live_app is not None:
        settings = getattr(getattr(live_app.state, "sm", None), "settings", None)
        app_loc = getattr(settings, "i18n_default_locale", None)
        if app_loc:
            return _normalize_locale(str(app_loc))
    env_loc = os.environ.get("SM_I18N_DEFAULT_LOCALE")
    if env_loc:
        return _normalize_locale(env_loc)
    return _normalize_locale(await asyncio.to_thread(_worker_db_default_locale))


def _lookup(data: dict[str, Any], path: tuple[str, ...]) -> str | None:
    node: Any = data
    for part in path:
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node if isinstance(node, str) else None


def localized_text(section: str, key: str, *, locale: str | None = None, **params: Any) -> str:
    """Format ``newsletter.<section>.<key>`` from bundled locales with ``en`` fallback."""
    lang = notification_locale(locale)
    path = (*section.split("."), key)
    template = _lookup(_catalogue(lang), path) or _lookup(_catalogue(_DEFAULT_LOCALE), path) or key
    return template.format(**params) if params else template


def pause_reason_text(reason_code: str, *, locale: str | None = None) -> str | None:
    """Localized pause reason from ``sending.paused_code.<reason_code>``, or ``None`` if unknown."""
    lang = notification_locale(locale)
    path = ("sending", "paused_code", reason_code)
    return _lookup(_catalogue(lang), path) or _lookup(_catalogue(_DEFAULT_LOCALE), path)


async def author_can_view_campaign(
    session: AsyncSession,
    *,
    tenant_id: str,
    campaign_id: int,
    author_id: str,
    list_type_key: str | None = None,
) -> bool:
    """Fail-closed check that ``author_id`` currently holds ``newsletter.view`` and list access."""
    try:
        principal = await principal_for(session, author_id, tenant_id)
        if principal is None or not principal.has(constants.PERM_VIEW):
            return False
        resolved_list = list_type_key
        if resolved_list is None:
            resolved_list = (
                await session.execute(
                    select(col(Campaign.list_type_key)).where(
                        col(Campaign.id) == campaign_id,
                        col(Campaign.tenant_id) == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if not resolved_list:
                return False
        roles = caller_roles_from_permissions(principal.roles, principal.permissions)
        return await can_read_campaign_list(
            session, tenant_id=tenant_id, type_key=str(resolved_list), roles=roles
        )
    except Exception as exc:
        logger.warning(
            "newsletter.notifications: author access check failed for campaign %s (%s)",
            campaign_id,
            type(exc).__name__,
        )
        return False


async def check_author_access_in_worker(
    *,
    tenant_id: str,
    campaign_id: int,
    author_id: str,
    list_type_key: str | None = None,
    session_factory: SessionFactory | None = None,
) -> bool:
    """Run :func:`author_can_view_campaign` in a fresh read-only worker session (fail closed)."""
    try:
        factory = session_factory or newsletter_worker.worker_session_factory()
        with tenant_scope(tenant_id):
            async with factory() as session:
                allowed = await author_can_view_campaign(
                    session,
                    tenant_id=tenant_id,
                    campaign_id=campaign_id,
                    author_id=author_id,
                    list_type_key=list_type_key,
                )
                await finalize_session(session)
        return allowed
    except Exception as exc:
        logger.warning(
            "newsletter.notifications: worker access check failed for campaign %s (%s)",
            campaign_id,
            type(exc).__name__,
        )
        return False
