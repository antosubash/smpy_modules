"""Runtime availability, localization, kind registration, and safe delivery."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
import weakref
from functools import cache
from importlib import resources
from typing import Any, Final

from sm_images.core import constants

__all__ = [
    "KIND_PROCESSING_FAILED",
    "KIND_PROCESSING_FINISHED",
    "LABEL_KEY_PROCESSING_FAILED",
    "LABEL_KEY_PROCESSING_FINISHED",
    "collection_link",
    "configure_app",
    "localized_text",
    "notification_locale",
    "notifications_available",
    "plural_text",
    "register_notification_kinds",
    "resolve_notification_locale",
    "send_safe",
]

logger = logging.getLogger(__name__)

KIND_PROCESSING_FINISHED: Final = "images.processing_finished"
KIND_PROCESSING_FAILED: Final = "images.processing_failed"
LABEL_KEY_PROCESSING_FINISHED: Final = "images.notifications.processing_finished"
LABEL_KEY_PROCESSING_FAILED: Final = "images.notifications.processing_failed"
LABEL_PROCESSING_FINISHED: Final = "Image processing finished"
LABEL_PROCESSING_FAILED: Final = "Image processing failed"

_DEFAULT_LOCALE: Final = "en"
_TITLE_MAX: Final = 200
_BODY_MAX: Final = 2000
_DEDUPE_MAX: Final = 128

_app_ref: weakref.ref[Any] | None = None


def configure_app(app: Any | None) -> None:
    """Bind the live FastAPI app (weakref when supported) for module and locale checks."""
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


def register_notification_kinds() -> None:
    """Register Images notification kinds when ``simple_module_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return
    for key, label_key, label in (
        (KIND_PROCESSING_FINISHED, LABEL_KEY_PROCESSING_FINISHED, LABEL_PROCESSING_FINISHED),
        (KIND_PROCESSING_FAILED, LABEL_KEY_PROCESSING_FAILED, LABEL_PROCESSING_FAILED),
    ):
        register_kind(NotificationKind(key=key, label_key=label_key, label=label))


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


def _static_locale(locale: str | None = None) -> str | None:
    if locale:
        return _normalize_locale(locale)
    live_app = _app_ref() if _app_ref is not None else None
    if live_app is not None:
        settings = getattr(getattr(live_app.state, "sm", None), "settings", None)
        app_loc = getattr(settings, "i18n_default_locale", None)
        if app_loc:
            return _normalize_locale(str(app_loc))
    env_loc = os.environ.get("SM_I18N_DEFAULT_LOCALE")
    return _normalize_locale(env_loc) if env_loc else None


def notification_locale(locale: str | None = None) -> str:
    """Resolve the active locale synchronously (falls back to ``en``)."""
    return _static_locale(locale) or _normalize_locale(_worker_db_default_locale())


async def resolve_notification_locale(locale: str | None = None) -> str:
    """Resolve the active locale without blocking the event loop on DB reads."""
    return _static_locale(locale) or _normalize_locale(
        await asyncio.to_thread(_worker_db_default_locale)
    )


def _lookup(data: dict[str, Any], path: tuple[str, ...]) -> str | None:
    node: Any = data
    for part in path:
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node if isinstance(node, str) else None


def localized_text(section: str, key: str, *, locale: str | None = None, **params: Any) -> str:
    """Format ``images.<section>.<key>`` from bundled locales with ``en`` fallback."""
    lang = notification_locale(locale)
    path = (*section.split("."), key)
    template = _lookup(_catalogue(lang), path) or _lookup(_catalogue(_DEFAULT_LOCALE), path) or key
    return template.format(**params) if params else template


def plural_text(count: int, singular_key: str, plural_key: str, *, locale: str) -> str:
    key = singular_key if count == 1 else plural_key
    return localized_text("notifications", key, locale=locale, count=count)


def collection_link(collection_id: uuid.UUID) -> str:
    return f"{constants.VIEW_PREFIX}/{collection_id}"


def _clamp(text: str, limit: int) -> str:
    return text.replace("\x00", "").strip()[:limit]


async def _notify_in_worker(
    *,
    tenant_id: str,
    recipients: list[str],
    kind: str,
    title: str,
    body: str,
    link: str,
    dedupe_key: str,
) -> list[uuid.UUID]:
    try:
        from sm_notifications.contracts import notify_in_worker
    except ImportError:
        return []
    return await notify_in_worker(
        tenant_id=tenant_id,
        recipients=recipients,
        kind=kind,
        title=title,
        body=body,
        link=link,
        dedupe_key=dedupe_key,
    )


async def send_safe(
    *,
    tenant_id: str,
    recipient: str | None,
    kind: str,
    title: str,
    body: str,
    link: str,
    dedupe_key: str,
) -> None:
    user_id = (recipient or "").strip()
    if not user_id or not tenant_id:
        return
    try:
        await _notify_in_worker(
            tenant_id=tenant_id,
            recipients=[user_id],
            kind=kind,
            title=_clamp(title, _TITLE_MAX),
            body=_clamp(body, _BODY_MAX),
            link=link,
            dedupe_key=_clamp(dedupe_key, _DEDUPE_MAX),
        )
    except Exception:
        logger.warning(
            "images.notifications.send_failed kind=%s dedupe_key=%s",
            kind,
            dedupe_key,
            exc_info=True,
        )
