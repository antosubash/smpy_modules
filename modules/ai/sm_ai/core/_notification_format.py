"""Availability checks, localization, and payload formatting for AI notifications."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import weakref
from collections.abc import Mapping
from functools import cache
from importlib import resources
from typing import Any, Final

from sm_ai.core import constants

__all__ = [
    "DEFAULT_LOCALE",
    "ERROR_BODY_KEYS",
    "EXPECTED_CATALOGUE_KEYS",
    "MAX_BODY_LEN",
    "MAX_DEDUPE_LEN",
    "MAX_TITLE_LEN",
    "SUPPORTED_LOCALES",
    "build_dedupe_key",
    "build_failure_body",
    "build_title",
    "clean_text",
    "configure_app",
    "localized_text",
    "notifications_available",
    "resolve_notification_locale",
    "sanitize_link",
]

MAX_TITLE_LEN: Final = 200
MAX_BODY_LEN: Final = 2000
MAX_DEDUPE_LEN: Final = 128
DEFAULT_LOCALE: Final = "en"
SUPPORTED_LOCALES: Final = frozenset({"en", "de"})

ERROR_BODY_KEYS: Final[dict[str, str]] = {
    "ai_not_configured": "failed_body_ai_not_configured",
    "quota_exceeded": "failed_body_quota_exceeded",
    "usage_limit_exceeded": "failed_body_usage_limit_exceeded",
    "thread_busy": "failed_body_thread_busy",
    "approval_invalid": "failed_body_approval_invalid",
    "ai_error": "failed_body_ai_error",
}

EXPECTED_CATALOGUE_KEYS: Final[frozenset[str]] = frozenset(
    {
        "job_finished",
        "job_failed",
        "default_agent_label",
        "finished_title",
        "finished_body",
        "approval_title",
        "approval_body",
        "failed_title",
        *ERROR_BODY_KEYS.values(),
    }
)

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


def _worker_default_locale() -> str | None:
    """Resolve host default locale in a worker (env -> .env -> DB overrides -> default)."""
    try:
        from background_tasks.core import sync_db
        from simple_module_hosting.config._preapp_config import (
            apply_host_overrides,
            load_host_overrides,
        )
        from simple_module_hosting.config.host_settings import HostSettings

        overrides = load_host_overrides(sync_db.async_database_url(), strict=False)
        stored = apply_host_overrides(overrides)
        value = HostSettings(**stored).i18n_default_locale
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


def _normalize_locale(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    code = raw.strip().lower().replace("_", "-").split("-", 1)[0]
    return code if code in SUPPORTED_LOCALES else None


def _static_locale(request_metadata: Mapping[str, Any] | None = None) -> str | None:
    if isinstance(request_metadata, Mapping):
        req_locale = _normalize_locale(request_metadata.get("locale"))
        if req_locale is not None:
            return req_locale

    live_app = _app_ref() if _app_ref is not None else None
    if live_app is not None:
        sm_settings = getattr(getattr(live_app.state, "sm", None), "settings", None)
        app_locale = _normalize_locale(getattr(sm_settings, "i18n_default_locale", None))
        if app_locale is not None:
            return app_locale
        return DEFAULT_LOCALE

    return _normalize_locale(os.environ.get("SM_I18N_DEFAULT_LOCALE"))


async def resolve_notification_locale(request_metadata: Mapping[str, Any] | None = None) -> str:
    """Resolve notification locale without blocking the event loop on worker DB reads."""
    static = _static_locale(request_metadata)
    if static is not None:
        return static
    worker_locale = _normalize_locale(await asyncio.to_thread(_worker_default_locale))
    return worker_locale or DEFAULT_LOCALE


@cache
def _load_notifications_catalogue(locale: str) -> dict[str, str]:
    target = locale if locale in SUPPORTED_LOCALES else DEFAULT_LOCALE
    path = resources.files("sm_ai") / "locales" / f"{target}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    section = data.get("notifications", {})
    return {str(k): str(v) for k, v in section.items() if isinstance(v, str)}


def localized_text(key: str, *, locale: str, **params: object) -> str:
    """Resolve a ``notifications.<key>`` string for ``locale``, falling back to English."""
    catalogue = _load_notifications_catalogue(locale)
    template = catalogue.get(key)
    if template is None:
        template = _load_notifications_catalogue(DEFAULT_LOCALE).get(key, key)
    return template.format(**params) if params else template


def clean_text(value: str, limit: int) -> str:
    """Strip NUL bytes and outer whitespace, clipping to ``limit``."""
    cleaned = value.replace("\0", "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…" if limit > 1 else cleaned[:limit]


def build_title(template_key: str, label: str, *, locale: str) -> str:
    """Format a localized title, clipping ``label`` first so the outcome suffix survives."""
    cleaned_label = label.replace("\0", "").strip()
    if not cleaned_label:
        cleaned_label = localized_text("default_agent_label", locale=locale)
    overhead = len(localized_text(template_key, locale=locale, label=""))
    label_budget = max(1, MAX_TITLE_LEN - overhead)
    bounded_label = clean_text(cleaned_label, label_budget)
    return clean_text(
        localized_text(template_key, locale=locale, label=bounded_label), MAX_TITLE_LEN
    )


def build_failure_body(error_code: str, *, locale: str) -> str:
    """Return a safe, localized failure description derived strictly from ``error_code``."""
    key = ERROR_BODY_KEYS.get(error_code, ERROR_BODY_KEYS["ai_error"])
    return clean_text(localized_text(key, locale=locale), MAX_BODY_LEN)


def build_dedupe_key(kind: str, event: str, *parts: str) -> str:
    """Build an unambiguous, <=128-char deduplication key for ``(kind, event, *parts)``."""
    cleaned = [part.replace("\0", "").strip() for part in parts]
    prefix = f"{kind}:{event}"
    if all(p and ":" not in p for p in cleaned):
        raw = ":".join([prefix, *cleaned])
        if len(raw) <= MAX_DEDUPE_LEN:
            return raw
    payload = json.dumps([kind, event, *cleaned], separators=(",", ":"), ensure_ascii=True)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]
    head = ":".join([prefix, *(p.replace(":", "_") for p in cleaned if p)])
    return f"{head[: MAX_DEDUPE_LEN - len(digest) - 1]}:{digest}"


def sanitize_link(link: str | None) -> str | None:
    """Validate a relative notification link against ``sm_notifications.contracts.check_link``."""
    if not isinstance(link, str):
        return None
    cleaned = link.strip()
    if not cleaned:
        return None
    try:
        from sm_notifications.contracts import check_link

        return check_link(cleaned, public_origin="")
    except (ImportError, ValueError):
        return None
