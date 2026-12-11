"""``notify_in_worker()``: notify outside a request (Celery tasks and workflow steps)."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from typing import Any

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


def _known_tenancy() -> TenancyMode | None:
    """Return the host's tenancy mode if known without querying the DB, else ``None``."""
    from background_tasks.core import sync_db
    from simple_module_hosting.config.host_settings import HostSettings

    app = st.live_app()
    if app is not None:
        return mode_of(app)
    tenancy = st.installed_tenancy()
    if tenancy is not None:
        return tenancy
    wt = sync_db.worker_tenancy()
    if wt is not None:
        return TenancyMode.MULTI if wt.multi_tenant else TenancyMode.SINGLE
    if sync_db.engine_tenancy().tenant_strict:
        return TenancyMode.MULTI
    try:
        if HostSettings().multi_tenant:
            return TenancyMode.MULTI
    except Exception:
        return TenancyMode.MULTI
    return None


async def _hydrate_host_settings(db: Any) -> Any | None:
    """Hydrate ``HostSettings`` from ``db`` (env outranks DB), or ``None`` if no table."""
    from simple_module_core.settings.settings_hydrate import hydrate_settings
    from simple_module_db.queries.stored_settings import (
        SessionOverrideSource,
        settings_table_exists,
    )
    from simple_module_hosting.config.host_settings import HostSettings

    if not await settings_table_exists(db):
        return None
    return await hydrate_settings(
        HostSettings, SessionOverrideSource(db), _HOST_PACKAGE, lenient=True
    )


async def _hydrate_notifications_settings(db: Any) -> st.NotificationsSettings | None:
    """Hydrate ``NotificationsSettings`` from ``db`` (env outranks DB), or ``None`` if no table."""
    from simple_module_core.settings.settings_hydrate import hydrate_settings
    from simple_module_db.queries.stored_settings import (
        SessionOverrideSource,
        settings_table_exists,
    )

    if not await settings_table_exists(db):
        return None
    return await hydrate_settings(
        st.NotificationsSettings, SessionOverrideSource(db), constants.PACKAGE, lenient=True
    )


async def _resolve_worker_context(db: Any, *, host_settings: Any | None = None) -> tuple[str, bool]:
    """Resolve ``(public_origin, email_enabled)`` for a worker notification.

    In a web process (eager execution), read the live app's current settings
    directly (an explicitly cleared live origin is authoritative). In a worker
    process, hydrate host and notification settings directly from env + DB so
    every call sees fresh values without building a headless app; read errors
    fail closed (relative links only, email suppressed).
    """
    from simple_module_hosting.config.host_settings import HostSettings
    from simple_module_hosting.pipeline.public_urls import public_origin

    app = st.live_app()
    if app is not None:
        return st.origin_of(app), st.current_settings(app).email_enabled

    try:
        host = host_settings if host_settings is not None else await _hydrate_host_settings(db)
    except Exception as exc:
        logger.warning(
            "notifications: could not read host settings in worker (%s)", type(exc).__name__
        )
        await db.rollback()
        origin = ""
    else:
        if host is not None:
            origin = public_origin(host)
        else:
            env_origin = public_origin(HostSettings())
            origin = env_origin or (st.current_origin() if st.has_installed_services() else "")

    try:
        notif = await _hydrate_notifications_settings(db)
    except Exception as exc:
        logger.warning(
            "notifications: could not read email_enabled in worker (%s); suppressing email",
            type(exc).__name__,
        )
        await db.rollback()
        email_enabled = False
    else:
        email_enabled = (
            notif.email_enabled if notif is not None else st.current_settings().email_enabled
        )

    return origin, email_enabled


async def _resolve_default_tenant(db: Any) -> tuple[str, Any | None]:
    """Confirm single-tenant from DB when no process-level tenancy was known."""
    try:
        host = await _hydrate_host_settings(db)
    except Exception as exc:
        logger.warning(
            "notifications: could not verify host tenancy in worker (%s)", type(exc).__name__
        )
        await db.rollback()
        raise TenantUnbound(
            "tenant_id is required when notifying from a worker with unknown tenancy"
        ) from exc
    if host is not None and host.multi_tenant:
        raise TenantUnbound(
            "tenant_id is required when notifying from a worker on a multi-tenant host"
        )
    return DEFAULT_TENANT, host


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
                public_origin, email_enabled = await _resolve_worker_context(db)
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
                )
                await db.commit()
        return created

    async with worker_session_factory()() as db:
        tenant, host = await _resolve_default_tenant(db)
        with tenant_scope(tenant):
            public_origin, email_enabled = await _resolve_worker_context(db, host_settings=host)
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
            )
            await db.commit()
    return created
