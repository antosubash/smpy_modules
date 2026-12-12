"""``notify_in_worker()``: notify outside a request (Celery tasks and workflow steps)."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict

from sm_notifications.core import constants
from sm_notifications.core import settings as st
from sm_notifications.core.tenancy import (
    DEFAULT_TENANT,
    TenancyMode,
    TenantUnbound,
    mode_of,
    tenant_scope,
)

__all__ = ["notify_in_worker"]

logger = logging.getLogger(__name__)

_HOST_PACKAGE = "host"
_UNSET: Any = object()


class _TenancyEnv(BaseSettings):
    """Read only ``SM_MULTI_TENANT`` without failing on unrelated host env vars."""

    model_config = SettingsConfigDict(env_prefix="SM_", extra="ignore")
    multi_tenant: bool = False


def _known_tenancy() -> TenancyMode | None:
    """Return the host's tenancy mode if known without querying the DB, else ``None``."""
    from background_tasks.core import sync_db
    from simple_module_core.settings.dotenv import find_env_file

    app = st.live_app()
    if app is not None:
        return mode_of(app)
    wt = sync_db.worker_tenancy()
    if wt is not None:
        return TenancyMode.MULTI if wt.multi_tenant else TenancyMode.SINGLE
    if sync_db.engine_tenancy().tenant_strict:
        return TenancyMode.MULTI
    try:
        env_tenancy = _TenancyEnv(_env_file=find_env_file())  # pyright: ignore[reportCallIssue] - pydantic-settings runtime kwarg
    except Exception:
        return TenancyMode.MULTI
    if env_tenancy.multi_tenant:
        return TenancyMode.MULTI
    if "multi_tenant" in env_tenancy.model_fields_set:
        return TenancyMode.SINGLE
    return None


async def _override_source(db: Any) -> Any | None:
    """Return a ``SessionOverrideSource`` when ``settings_setting`` exists, else ``None``."""
    from simple_module_db.queries.stored_settings import (
        SessionOverrideSource,
        settings_table_exists,
    )

    if not await settings_table_exists(db):
        return None
    return SessionOverrideSource(db)


async def _hydrate_strict_bool_field(
    store: Any, cls: type[Any], package: str, strict_field: str
) -> Any:
    """Hydrate ``cls`` leniently, but fail closed if ``strict_field`` is not a valid bool in DB."""
    from simple_module_core.settings.settings_hydrate import (
        build_settings,
        env_supplied_fields,
    )
    from simple_module_core.settings.stored_settings import parse_stored_value

    raw_overrides = await store.get_overrides(package)
    if strict_field in raw_overrides and strict_field not in env_supplied_fields(cls):
        raw, vtype = raw_overrides[strict_field]
        parsed = parse_stored_value(raw, vtype)
        if not isinstance(parsed, bool):
            raise ValueError(f"{package}.{strict_field} must be a boolean")
    return build_settings(cls, raw_overrides, lenient=True)


async def _hydrate_tenancy(store: Any | None) -> bool:
    """Return ``host.multi_tenant`` from ``store`` independently of other host settings."""
    if store is None:
        return False
    hydrated = await _hydrate_strict_bool_field(store, _TenancyEnv, _HOST_PACKAGE, "multi_tenant")
    return bool(hydrated.multi_tenant)


async def _hydrate_host_settings(store: Any | None) -> Any | None:
    """Hydrate ``HostSettings`` from ``store`` (env outranks DB), or ``None``."""
    from simple_module_core.settings.settings_hydrate import hydrate_settings
    from simple_module_hosting.config.host_settings import HostSettings

    if store is None:
        return None
    return await hydrate_settings(HostSettings, store, _HOST_PACKAGE, lenient=True)


async def _hydrate_notifications_settings(
    store: Any | None,
) -> st.NotificationsSettings | None:
    """Hydrate ``NotificationsSettings`` from ``store`` (strict on ``email_enabled``)."""
    if store is None:
        return None
    return await _hydrate_strict_bool_field(
        store, st.NotificationsSettings, constants.PACKAGE, "email_enabled"
    )


async def _resolve_worker_context(db: Any, *, store: Any = _UNSET) -> tuple[str, bool, bool]:
    """Resolve ``(public_origin, email_enabled, push_enabled)`` for a worker notification.

    In a web process (eager execution), read the live app's current settings
    directly (an explicitly cleared live origin is authoritative). In a worker
    process, hydrate host and notification settings directly from env + DB so
    every call sees fresh values without building a headless app; read or
    validation errors fail closed (relative links only, email and push suppressed).
    """
    from simple_module_core.settings.settings_hydrate import env_supplied_fields
    from simple_module_hosting.config.host_settings import HostSettings
    from simple_module_hosting.pipeline.public_urls import public_origin

    app = st.live_app()
    if app is not None:
        settings = st.current_settings(app)
        return st.origin_of(app), settings.email_enabled, st.push_configured(settings)

    if store is _UNSET:
        try:
            store = await _override_source(db)
        except Exception as exc:
            logger.warning(
                "notifications: could not inspect settings table in worker (%s)",
                type(exc).__name__,
            )
            await db.rollback()
            return "", False, False

    try:
        host = await _hydrate_host_settings(store)
        if host is not None:
            origin = public_origin(host)
        elif "public_base_url" in env_supplied_fields(HostSettings):
            origin = public_origin(HostSettings())
        else:
            origin = st.current_origin()
    except Exception as exc:
        logger.warning(
            "notifications: could not read host settings in worker (%s)", type(exc).__name__
        )
        await db.rollback()
        origin = ""

    try:
        notif = await _hydrate_notifications_settings(store)
    except Exception as exc:
        logger.warning(
            "notifications: could not read settings in worker (%s); suppressing email and push",
            type(exc).__name__,
        )
        await db.rollback()
        email_enabled = False
        push_enabled = False
    else:
        active = notif if notif is not None else st.current_settings()
        email_enabled = active.email_enabled
        push_enabled = st.push_configured(active)

    return origin, email_enabled, push_enabled


async def _resolve_default_tenant(db: Any) -> tuple[str, Any | None]:
    """Confirm single-tenant from DB when no process-level tenancy was known."""
    try:
        store = await _override_source(db)
        multi = await _hydrate_tenancy(store)
    except Exception as exc:
        logger.warning(
            "notifications: could not verify host tenancy in worker (%s)", type(exc).__name__
        )
        await db.rollback()
        raise TenantUnbound(
            "tenant_id is required when notifying from a worker with unknown tenancy"
        ) from exc
    if multi:
        raise TenantUnbound(
            "tenant_id is required when notifying from a worker on a multi-tenant host"
        )
    return DEFAULT_TENANT, store


async def notify_in_worker(
    *,
    tenant_id: str | None = None,
    recipients: Sequence[str],
    kind: str,
    title: str,
    body: str | None = None,
    link: str | None = None,
    dedupe_key: str | None = None,
) -> list[uuid.UUID]:
    """Notify ``recipients`` from a Celery worker or workflow step (outside a request).

    Opens its own async session on the worker database under ``tenant_id`` (required
    on a multi-tenant host unless a tenant is already bound; defaults to ``"default"``
    on a single-tenant host), resolves the host's public origin and notification
    settings, writes the rows, and commits so delivery and live updates are kicked.
    """
    from simple_module_db.models.listeners import current_tenant_id

    from sm_notifications.contracts.notify import _notify
    from sm_notifications.core.worker import worker_session_factory

    async def _write(db: Any, *, store: Any = _UNSET) -> list[uuid.UUID]:
        public_origin, email_enabled, push_enabled = await _resolve_worker_context(db, store=store)
        created = await _notify(
            db,
            recipients=recipients,
            kind=kind,
            title=title,
            body=body,
            link=link,
            dedupe_key=dedupe_key,
            public_origin=public_origin,
            email_enabled=email_enabled,
            push_enabled=push_enabled,
        )
        await db.commit()
        return created

    chosen = tenant_id if tenant_id is not None else current_tenant_id.get()
    if chosen is None:
        mode = _known_tenancy()
        if mode is TenancyMode.MULTI:
            raise TenantUnbound(
                "tenant_id is required when notifying from a worker on a multi-tenant host"
            )
        if mode is TenancyMode.SINGLE:
            chosen = DEFAULT_TENANT

    if chosen is not None:
        with tenant_scope(chosen):
            async with worker_session_factory()() as db:
                return await _write(db)

    async with worker_session_factory()() as db:
        tenant, store = await _resolve_default_tenant(db)
        with tenant_scope(tenant):
            return await _write(db, store=store)
