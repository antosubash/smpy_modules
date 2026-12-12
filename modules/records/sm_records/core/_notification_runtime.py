"""Runtime availability, localization and fail-closed access checks for Records notifications."""

from __future__ import annotations

import contextlib
import logging
import weakref
from collections.abc import Mapping, Sequence
from typing import Any

from simple_module_core.access.principals import PRINCIPALS_KEY
from simple_module_core.access.resources import ACTION_VIEW
from simple_module_core.access.user_directory import chunked
from simple_module_db import principal_for
from sqlalchemy.ext.asyncio import AsyncSession

from sm_records.core import constants
from sm_records.core.tenancy import DEFAULT_TENANT, bound_tenant
from sm_records.models import Record, RecordType
from sm_records.public_submissions import strings

__all__ = [
    "configure_app",
    "filter_authorized_recipients",
    "localized_status",
    "localized_text",
    "notification_locale",
    "notifications_available",
    "register_notification_kinds",
]

logger = logging.getLogger(__name__)
_app_ref: weakref.ref[Any] | None = None
_apps_by_bind: weakref.WeakKeyDictionary[Any, weakref.ref[Any]] = weakref.WeakKeyDictionary()


def _extract_sync_engine(app: Any) -> Any | None:
    db_state = getattr(getattr(getattr(app, "state", None), "sm", None), "db", None)
    engine = getattr(db_state, "engine", None)
    if engine is None:
        return None
    return getattr(engine, "sync_engine", engine)


def configure_app(app: Any | None) -> None:
    """Bind a live FastAPI app (indexed by its DB engine when available) for runtime checks."""
    global _app_ref
    if app is None:
        _app_ref = None
        _apps_by_bind.clear()
        return
    try:
        ref: weakref.ref[Any] = weakref.ref(app)
    except TypeError:
        _app_ref = None
        return
    _app_ref = ref
    sync_engine = _extract_sync_engine(app)
    if sync_engine is not None:
        with contextlib.suppress(TypeError):
            _apps_by_bind[sync_engine] = ref


def _live_app(db: AsyncSession | None = None) -> Any | None:
    if db is not None:
        try:
            bind = db.sync_session.get_bind()
        except Exception:
            bind = None
        if bind is not None:
            bind_engine = getattr(bind, "engine", bind)
            ref = _apps_by_bind.get(bind_engine)
            if ref is not None:
                return ref()
            if _apps_by_bind:
                return None
    return _app_ref() if _app_ref is not None else None


def notifications_available(db: AsyncSession | None = None) -> bool:
    """True when ``simple_module_notifications`` is importable and mounted (if an app is booted)."""
    live_app = _live_app(db)
    if live_app is not None:
        modules = getattr(getattr(live_app.state, "sm", None), "modules", None)
        if modules is not None and not any(
            getattr(getattr(m, "meta", None), "name", None) == constants._MODULE_NOTIFICATIONS
            for m in modules
        ):
            return False
    try:
        from sm_notifications.contracts import notify as _notify  # noqa: F401
    except ImportError:
        return False
    return True


def register_notification_kinds() -> bool:
    """Register records notification kinds when ``simple_module_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return False
    try:
        register_kind(
            NotificationKind(
                key=constants.NOTIFICATION_KIND_ASSIGNED_CHANGED,
                label_key=constants.NOTIFICATION_LABEL_KEY_ASSIGNED_CHANGED,
                label=constants.NOTIFICATION_LABEL_ASSIGNED_CHANGED,
            )
        )
    except Exception as exc:
        logger.warning(
            "records.notifications: failed to register notification kinds (%s)",
            type(exc).__name__,
        )
        return False
    return True


def _norm(raw: str | None) -> str | None:
    return raw.replace("_", "-") if isinstance(raw, str) else None


def notification_locale(locale: str | None = None, *, db: AsyncSession | None = None) -> str:
    """Resolve the notification locale from explicit value or live app settings."""
    app_loc: str | None = None
    live_app = _live_app(db)
    if live_app is not None:
        settings = getattr(getattr(live_app.state, "sm", None), "settings", None)
        raw = getattr(settings, "i18n_default_locale", None)
        if raw:
            app_loc = str(raw)
    return strings.catalogue_locale(_norm(locale), _norm(app_loc))


def localized_text(key: str, *, locale: str | None = None, **params: Any) -> str:
    """Format ``records.notifications.messages.<key>`` with ``en`` fallback."""
    lang = strings.catalogue_locale(_norm(locale))
    return strings.text(key, lang, section="notifications.messages", **params)


def localized_status(status: str, *, locale: str | None = None) -> str:
    """Resolve a localized label for ``RecordStatus`` value ``status``."""
    lang = strings.catalogue_locale(_norm(locale))
    resolved = strings.text(status, lang, section="notifications.statuses")
    return status if resolved == f"notifications.statuses.{status}" else resolved


def _role_map(db: AsyncSession | None = None) -> Mapping[str, Any] | None:
    live_app = _live_app(db)
    if live_app is None:
        return None
    sm = getattr(getattr(live_app, "state", None), "sm", None)
    registry = getattr(sm, "permissions", None)
    return registry.role_map if registry is not None else None


def _is_single_tenant(registry: Any, tenant_id: str) -> bool:
    """Return True only when single-tenant mode is positively established for ``default``."""
    return tenant_id == DEFAULT_TENANT and not bool(getattr(registry, "multi_tenant", True))


async def _filter_active_directory_users(
    db: AsyncSession, registry: Any, candidate_ids: Sequence[str]
) -> list[str]:
    """Bulk-filter candidates through the configured user directory when available."""
    directory = getattr(registry, "directory", None)
    get_many = getattr(directory, "get_many", None)
    if get_many is None:
        return list(candidate_ids)
    active: list[str] = []
    try:
        for group in chunked(candidate_ids):
            async with db.begin_nested():
                found = await get_many(db, list(group), with_roles=False)
            for uid in group:
                account = found.get(uid)
                if account is not None and bool(getattr(account, "is_active", False)):
                    active.append(uid)
    except Exception as exc:
        logger.warning(
            "records.notifications: user directory lookup failed (%s)", type(exc).__name__
        )
        return []
    return active


async def _filter_tenant_members(
    db: AsyncSession, registry: Any, tenant_id: str, candidate_ids: Sequence[str]
) -> list[str]:
    """Verify tenant is active and candidates are members via the configured registry providers."""
    tenant_active = getattr(registry, "tenant_active", None)
    if tenant_active is not None:
        try:
            async with db.begin_nested():
                if not await tenant_active(db, tenant_id):
                    return []
        except Exception as exc:
            logger.warning(
                "records.notifications: tenant active check failed (%s)", type(exc).__name__
            )
            return []
    membership_role = getattr(registry, "membership_role", None)
    if membership_role is None:
        return []
    members: list[str] = []
    for uid in candidate_ids:
        try:
            async with db.begin_nested():
                role = await membership_role(db, uid, tenant_id)
        except Exception as exc:
            logger.warning(
                "records.notifications: tenant membership lookup failed (%s)", type(exc).__name__
            )
            continue
        if role is not None:
            members.append(uid)
    return members


async def filter_authorized_recipients(
    db: AsyncSession,
    rtype: RecordType,
    record: Record,
    candidates: Sequence[str],
) -> list[str]:
    """Fail-closed check: tenant match, active directory account, membership, and record access."""
    if not candidates:
        return []
    tenant_id = bound_tenant()
    rtype_tenant = getattr(rtype, "tenant_id", None)
    record_tenant = getattr(record, "tenant_id", None)
    if (rtype_tenant is not None and rtype_tenant != tenant_id) or (
        record_tenant is not None and record_tenant != tenant_id
    ):
        return []
    registry = db.info.get(PRINCIPALS_KEY)
    if registry is None:
        return []
    active = await _filter_active_directory_users(db, registry, candidates)
    if not active:
        return []
    if not _is_single_tenant(registry, tenant_id):
        active = await _filter_tenant_members(db, registry, tenant_id, active)
        if not active:
            return []
    # Lazy import breaks the module-load cycle:
    # records.services.records -> core.notifications -> core._notification_runtime -> core.live
    # -> records.services.types -> records.services.records.
    from sm_records.core.live import RECORD_LIST_POLICY

    role_map = _role_map(db)
    allowed: list[str] = []
    for uid in active:
        try:
            async with db.begin_nested():
                principal = await principal_for(db, uid, tenant_id)
        except Exception as exc:
            logger.warning(
                "records.notifications: principal lookup failed (%s)", type(exc).__name__
            )
            continue
        if principal is None:
            continue
        if RECORD_LIST_POLICY.can(principal, ACTION_VIEW, rtype, role_map=role_map):
            allowed.append(uid)
    return allowed
