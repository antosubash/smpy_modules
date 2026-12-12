"""Optional realtime progress notifications for images background processing."""

from __future__ import annotations

import contextlib
import logging
import uuid

from fastapi import FastAPI, HTTPException, Request
from simple_module_core.access.resources import ACTION_EDIT, ACTION_VIEW, ResourcePrincipal
from sqlmodel import col, select

from sm_images.core import constants
from sm_images.core.access import POLICY
from sm_images.core.tenancy import TenantRequired, resolve_admin, tenant_scope
from sm_images.models import Collection

logger = logging.getLogger(__name__)


async def _authorize_collection_action(
    request: Request,
    principal: ResourcePrincipal,
    key: str | None,
    *,
    action: str,
) -> bool:
    """Authorize a browser SSE subscription against ``images.view`` and ``POLICY``."""
    if key is None or principal.user_id is None or not principal.has(constants.PERM_VIEW):
        return False
    try:
        collection_id = uuid.UUID(key)
    except (ValueError, TypeError):
        return False
    try:
        tenant = resolve_admin(request)
    except (HTTPException, TenantRequired):
        return False
    sm = getattr(request.app.state, "sm", None)
    db_state = getattr(sm, "db", None)
    if db_state is None:
        return False
    stmt = POLICY.filter(
        principal,
        action,
        select(Collection.id).where(col(Collection.id) == collection_id),
    )
    with tenant_scope(tenant):
        async with db_state.session_factory() as db:
            return (await db.execute(stmt)).first() is not None


async def authorize_collection(
    request: Request,
    principal: ResourcePrincipal,
    key: str | None,
) -> bool:
    """Authorize a browser SSE subscription to ``images.collection:<collection_id>``."""
    return await _authorize_collection_action(request, principal, key, action=ACTION_VIEW)


async def authorize_collection_jobs(
    request: Request,
    principal: ResourcePrincipal,
    key: str | None,
) -> bool:
    """Authorize a browser SSE subscription to ``images.collection_jobs:<collection_id>``."""
    return await _authorize_collection_action(request, principal, key, action=ACTION_EDIT)


def register_realtime_channel(app: FastAPI) -> bool:
    """Register images channels when ``simple_module_realtime`` is installed and mounted."""
    try:
        from sm_realtime.contracts import ChannelSpec, register_channel
    except ImportError:
        return False
    if getattr(app.state, "sm_realtime", None) is None:
        return False
    specs = (
        ChannelSpec(
            name=constants.REALTIME_COLLECTION_CHANNEL,
            permission=constants.PERM_VIEW,
            authorize=authorize_collection,
        ),
        ChannelSpec(
            name=constants.REALTIME_COLLECTION_JOBS_CHANNEL,
            permission=constants.PERM_VIEW,
            authorize=authorize_collection_jobs,
        ),
    )
    for spec in specs:
        # Idempotent across in-process lifespan restarts.
        with contextlib.suppress(ValueError):
            register_channel(app, spec)
    return True


def _channels_for_event(event: str) -> tuple[str, ...]:
    if event == constants.REALTIME_EVENT_PIPELINE:
        return (constants.REALTIME_COLLECTION_JOBS_CHANNEL, constants.REALTIME_COLLECTION_CHANNEL)
    return (constants.REALTIME_COLLECTION_JOBS_CHANNEL,)


async def broadcast_collection(
    collection_id: uuid.UUID | str,
    *,
    event: str = constants.REALTIME_EVENT_PIPELINE,
    tenant_id: str | None = None,
) -> bool:
    """Best-effort async realtime notification for web endpoints (propagates across replicas)."""
    try:
        from sm_realtime.contracts import broadcast
    except ImportError:
        return False
    sent = False
    for channel in _channels_for_event(event):
        try:
            await broadcast(
                channel,
                key=str(collection_id),
                event=event,
                only=(),
                to_others=False,
                tenant_id=tenant_id,
            )
            sent = True
        except Exception:
            logger.debug(
                "images: async realtime broadcast skipped for %s:%s",
                channel,
                collection_id,
                exc_info=True,
            )
    return sent


def broadcast_collection_sync(
    collection_id: uuid.UUID | str,
    *,
    event: str = constants.REALTIME_EVENT_PIPELINE,
    tenant_id: str | None = None,
) -> bool:
    """Best-effort sync realtime notification for images Celery workers.

    Editor-only job events (``import``, ``regroup``, ``prompt``) are published
    only to ``images.collection_jobs`` (edit-gated). ``pipeline`` events are
    published to both ``images.collection_jobs`` and ``images.collection`` so
    view-only gallery screens refresh thumbnails without seeing editor-only jobs.
    """
    try:
        from sm_realtime.contracts import broadcast_sync
    except ImportError:
        return False
    sent = False
    for channel in _channels_for_event(event):
        try:
            sent = (
                broadcast_sync(
                    channel,
                    key=str(collection_id),
                    event=event,
                    only=(),
                    to_others=False,
                    tenant_id=tenant_id,
                )
                or sent
            )
        except Exception:
            logger.debug(
                "images: realtime broadcast skipped for %s:%s",
                channel,
                collection_id,
                exc_info=True,
            )
    return sent
