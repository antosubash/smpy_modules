"""Runtime availability, localization and fail-closed access checks for Records notifications."""

from __future__ import annotations

import contextlib
import importlib.resources
import json
import logging
import os
import weakref
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import Any, Final

from simple_module_core.access.principals import PRINCIPALS_KEY
from simple_module_core.access.resources import ACTION_VIEW
from simple_module_core.access.user_directory import chunked
from simple_module_db import principal_for
from simple_module_db.scoping.query_filter import engine_policy
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_records.core import constants
from sm_records.core.tenancy import DEFAULT_TENANT, bound_tenant
from sm_records.models import RecordType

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
_DEFAULT_LOCALE: Final = "en"
_SUPPORTED_LOCALES: Final[frozenset[str]] = frozenset({"en", "de"})
_FRAMEWORK_PRINCIPAL_FOR: Final = principal_for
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


def _normalize_locale(raw: str | None) -> str:
    if not raw:
        return _DEFAULT_LOCALE
    code = raw.strip().lower().replace("_", "-").split("-")[0]
    return code if code in _SUPPORTED_LOCALES else _DEFAULT_LOCALE


def notification_locale(locale: str | None = None, *, db: AsyncSession | None = None) -> str:
    """Resolve the notification locale from explicit value, live app settings, or env."""
    if locale:
        return _normalize_locale(locale)
    live_app = _live_app(db)
    if live_app is not None:
        settings = getattr(getattr(live_app.state, "sm", None), "settings", None)
        app_loc = getattr(settings, "i18n_default_locale", None)
        if app_loc:
            return _normalize_locale(str(app_loc))
    return _normalize_locale(os.environ.get("SM_I18N_DEFAULT_LOCALE"))


@lru_cache(maxsize=4)
def _catalogue(lang: str) -> dict[str, Any]:
    path = importlib.resources.files("sm_records") / "locales" / f"{lang}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _lookup(data: dict[str, Any], path: tuple[str, ...]) -> str | None:
    node: Any = data
    for part in path:
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node if isinstance(node, str) else None


def localized_text(key: str, *, locale: str | None = None, **params: Any) -> str:
    """Format ``records.notifications.messages.<key>`` with ``en`` fallback."""
    lang = notification_locale(locale)
    path = ("notifications", "messages", key)
    template = _lookup(_catalogue(lang), path) or _lookup(_catalogue(_DEFAULT_LOCALE), path) or key
    return template.format(**params) if params else template


def localized_status(status: str, *, locale: str | None = None) -> str:
    """Resolve a localized label for ``RecordStatus`` value ``status``."""
    lang = notification_locale(locale)
    path = ("notifications", "statuses", status)
    return _lookup(_catalogue(lang), path) or _lookup(_catalogue(_DEFAULT_LOCALE), path) or status


def _role_map(db: AsyncSession | None = None) -> Mapping[str, Any] | None:
    live_app = _live_app(db)
    if live_app is None:
        return None
    sm = getattr(getattr(live_app, "state", None), "sm", None)
    registry = getattr(sm, "permissions", None)
    return registry.role_map if registry is not None else None


def _is_single_tenant(db: AsyncSession, tenant_id: str) -> bool:
    """Return True only when single-tenant mode is positively established for ``default``."""
    if tenant_id != DEFAULT_TENANT:
        return False
    registry = db.info.get(PRINCIPALS_KEY)
    if registry is not None:
        return not bool(getattr(registry, "multi_tenant", True))
    policy = engine_policy(db.sync_session)
    if policy is not None:
        return not bool(getattr(policy, "tenant_strict", True))
    return False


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


async def _member_subset(
    db: AsyncSession, tenant_id: str, candidate_ids: Sequence[str]
) -> set[str]:
    if not candidate_ids:
        return set()
    try:
        from tenants.core.constants import TenantStatus
        from tenants.models import Membership, Tenant
    except ImportError:
        return set()
    members: set[str] = set()
    try:
        for group in chunked(candidate_ids):
            async with db.begin_nested():
                stmt = (
                    select(col(Membership.user_id))
                    .join(Tenant, col(Tenant.id) == col(Membership.tenant_id))
                    .where(
                        col(Membership.tenant_id) == tenant_id,
                        col(Tenant.status) == TenantStatus.ACTIVE,
                        col(Membership.user_id).in_(group),
                    )
                )
                members.update((await db.execute(stmt)).scalars().all())
    except Exception as exc:
        logger.warning(
            "records.notifications: tenant membership lookup failed (%s)", type(exc).__name__
        )
        return set()
    return members


async def filter_authorized_recipients(
    db: AsyncSession,
    rtype: RecordType,
    candidates: Sequence[str],
) -> list[str]:
    """Fail-closed check: active directory account, tenant member, and record access."""
    if not candidates:
        return []
    registry = db.info.get(PRINCIPALS_KEY)
    if registry is None and principal_for is _FRAMEWORK_PRINCIPAL_FOR:
        return []
    tenant_id = getattr(rtype, "tenant_id", None) or bound_tenant()
    active = await _filter_active_directory_users(db, registry, candidates)
    if not active:
        return []
    if not _is_single_tenant(db, tenant_id):
        members = await _member_subset(db, tenant_id, active)
        active = [uid for uid in active if uid in members]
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
