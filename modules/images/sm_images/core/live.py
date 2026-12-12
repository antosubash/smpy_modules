"""Optional realtime progress notifications for images background processing."""

from __future__ import annotations

import logging
import uuid

from fastapi import FastAPI, HTTPException, Request
from simple_module_core.access.resources import ACTION_VIEW, ResourcePrincipal
from sqlmodel import col, select

from sm_images.core import constants
from sm_images.core.access import POLICY
from sm_images.core.tenancy import TenantRequired, resolve_admin, tenant_scope
from sm_images.models import Collection

logger = logging.getLogger(__name__)


async def authorize_collection(
    request: Request,
    principal: ResourcePrincipal,
    key: str | None,
) -> bool:
    """Authorize a browser SSE subscription to ``images.collection:<collection_id>``.

    Uses :data:`sm_images.core.access.POLICY` (``ImagesCollectionPolicy``) via
    ``POLICY.filter`` so owner, view/edit shares, ``images.manage``, and
    ``internal``/``public`` visibility all match the HTTP endpoints.
    """
    if key is None or principal.user_id is None:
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
        ACTION_VIEW,
        select(Collection.id).where(col(Collection.id) == collection_id),
    )
    with tenant_scope(tenant):
        async with db_state.session_factory() as db:
            return (await db.execute(stmt)).first() is not None


def register_realtime_channel(app: FastAPI) -> bool:
    """Register images channels when ``simple_module_realtime`` is installed and mounted."""
    try:
        from sm_realtime.contracts import ChannelSpec, register_channel
    except ImportError:
        return False
    if getattr(app.state, "sm_realtime", None) is None:
        return False
    spec = ChannelSpec(
        name=constants.REALTIME_COLLECTION_CHANNEL,
        authorize=authorize_collection,
    )
    try:
        register_channel(app, spec)
    except ValueError:
        # Idempotent across in-process lifespan restarts.
        return True
    return True


def broadcast_collection_sync(
    collection_id: uuid.UUID | str,
    *,
    event: str = constants.REALTIME_EVENT_PIPELINE,
    tenant_id: str | None = None,
) -> bool:
    """Best-effort sync realtime notification for images Celery workers."""
    try:
        from sm_realtime.contracts import broadcast_sync
    except ImportError:
        return False
    try:
        return broadcast_sync(
            constants.REALTIME_COLLECTION_CHANNEL,
            key=str(collection_id),
            event=event,
            only=(),
            to_others=False,
            tenant_id=tenant_id,
        )
    except Exception:
        logger.debug(
            "images: realtime broadcast skipped for collection %s", collection_id, exc_info=True
        )
        return False
