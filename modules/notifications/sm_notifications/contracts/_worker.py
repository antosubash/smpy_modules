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


def _is_single_tenant() -> bool:
    """Return ``True`` only when the host is confirmed single-tenant (fail closed)."""
    from background_tasks.core import sync_db
    from simple_module_hosting.config.host_settings import HostSettings

    app = st.live_app()
    if app is not None:
        return mode_of(app) is TenancyMode.SINGLE
    tenancy = st.installed_tenancy()
    if tenancy is not None:
        return tenancy is TenancyMode.SINGLE
    wt = sync_db.worker_tenancy()
    if wt is not None:
        return not wt.multi_tenant
    if sync_db.engine_tenancy().tenant_strict:
        return False
    try:
        return not bool(HostSettings().multi_tenant)
    except Exception:
        return False


def _resolve_worker_tenant(tenant_id: str | None) -> str:
    """Pick the tenant to bind (validation happens in :func:`tenant_scope`)."""
    from simple_module_db.models.listeners import current_tenant_id

    chosen = tenant_id if tenant_id is not None else current_tenant_id.get()
    if chosen is not None:
        return chosen
    if not _is_single_tenant():
        raise TenantUnbound(
            "tenant_id is required when notifying from a worker on a multi-tenant host"
        )
    return DEFAULT_TENANT


async def _db_email_enabled(db: Any) -> bool:
    """Hydrate ``email_enabled`` directly from ``db`` when no runtime is available.

    Fails closed (``False``) if the stored-settings read fails so a headless-app
    outage or backoff never bypasses the email kill switch.
    """
    from simple_module_core.settings.settings_hydrate import hydrate_settings
    from simple_module_db.queries.stored_settings import (
        SessionOverrideSource,
        settings_table_exists,
    )

    try:
        if not await settings_table_exists(db):
            return st.current_settings().email_enabled
        hydrated = await hydrate_settings(
            st.NotificationsSettings,
            SessionOverrideSource(db),
            constants.PACKAGE,
            lenient=True,
        )
        return hydrated.email_enabled
    except Exception as exc:
        logger.warning(
            "notifications: could not read email_enabled in worker (%s); suppressing email",
            type(exc).__name__,
        )
        await db.rollback()
        return False


async def _resolve_worker_context(db: Any) -> tuple[str, bool]:
    """Resolve ``(public_origin, email_enabled)`` for a worker notification.

    In a web process (eager execution), read the live app's current settings
    directly (an explicitly cleared live origin is authoritative). Otherwise
    resolve via the headless worker runtime so every call sees fresh DB-backed
    settings; when the headless runtime is unavailable, hydrate ``email_enabled``
    directly from ``db``.
    """
    from sm_notifications.delivery.worker_app import delivery_runtime

    app = st.live_app()
    if app is not None:
        return st.origin_of(app), st.current_settings(app).email_enabled
    runtime = await delivery_runtime(db)
    if runtime is not None:
        return runtime.public_base_url, runtime.settings.email_enabled
    email_enabled = await _db_email_enabled(db)
    origin = st.current_origin() if st.has_installed_services() else ""
    return origin, email_enabled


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
    from sm_notifications.contracts.notify import _notify
    from sm_notifications.core.worker import worker_session_factory

    tenant = _resolve_worker_tenant(tenant_id)
    with tenant_scope(tenant):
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
