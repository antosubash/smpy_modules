"""Optional realtime progress notifications for pagebuilder background jobs."""

from __future__ import annotations

import logging
import re
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from simple_module_core.access.resources import ACTION_VIEW, ResourcePrincipal
from sqlalchemy import false

from pagebuilder.core.permissions import PERM_EDIT
from pagebuilder.core.tenancy import resolve_admin, tenant_scope
from pagebuilder.models import MediaAltTextJob

logger = logging.getLogger(__name__)

REALTIME_BULK_ALT_TEXT_CHANNEL = "pagebuilder.bulk_alt_text"
REALTIME_EVENT_PROGRESS = "progress"
REALTIME_EVENT_COMPLETED = "completed"
REALTIME_EVENT_FAILED = "failed"

_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class BulkAltTextJobPolicy:
    """``ResourcePolicy`` for :class:`MediaAltTextJob` realtime subscriptions.

    Mirrors :mod:`pagebuilder.web.endpoints.api.media_ai`: only authenticated
    editors holding ``pagebuilder.edit`` may watch a bulk alt-text job.
    """

    def filter(self, principal: ResourcePrincipal, action: str, stmt: Any) -> Any:
        if action != ACTION_VIEW or principal.user_id is None:
            return stmt.where(false())
        if principal.has(PERM_EDIT):
            return stmt
        return stmt.where(false())

    def can(self, principal: ResourcePrincipal, action: str, obj: Any) -> bool:
        if action != ACTION_VIEW or principal.user_id is None or obj is None:
            return False
        return principal.has(PERM_EDIT)


BULK_ALT_TEXT_JOB_POLICY = BulkAltTextJobPolicy()


async def authorize_bulk_alt_text(
    request: Request,
    principal: ResourcePrincipal,
    key: str | None,
) -> bool:
    """Authorize a browser SSE subscription to ``pagebuilder.bulk_alt_text:<job_id>``."""
    if (
        key is None
        or _JOB_ID_RE.fullmatch(key) is None
        or principal.user_id is None
        or not principal.has(PERM_EDIT)
    ):
        return False
    try:
        tenant = resolve_admin(request)
    except HTTPException:
        return False
    sm = getattr(request.app.state, "sm", None)
    db_state = getattr(sm, "db", None)
    if db_state is None:
        return False
    with tenant_scope(tenant):
        async with db_state.session_factory() as db:
            job = await db.get(MediaAltTextJob, key)
    if job is None:
        return False
    return BULK_ALT_TEXT_JOB_POLICY.can(principal, ACTION_VIEW, job)


def register_realtime_channel(app: FastAPI) -> bool:
    """Register pagebuilder channels when ``simple_module_realtime`` is installed and mounted."""
    try:
        from sm_realtime.contracts import ChannelSpec, register_channel
    except ImportError:
        return False
    if getattr(app.state, "sm_realtime", None) is None:
        return False
    spec = ChannelSpec(
        name=REALTIME_BULK_ALT_TEXT_CHANNEL,
        authorize=authorize_bulk_alt_text,
    )
    try:
        register_channel(app, spec)
    except ValueError:
        # Idempotent across in-process lifespan restarts.
        return True
    return True


def broadcast_bulk_alt_text_sync(
    job_id: str,
    *,
    event: str = REALTIME_EVENT_PROGRESS,
    tenant_id: str | None = None,
) -> bool:
    """Best-effort sync realtime notification for bulk alt-text Celery workers."""
    try:
        from sm_realtime.contracts import broadcast_sync
    except ImportError:
        return False
    try:
        return broadcast_sync(
            REALTIME_BULK_ALT_TEXT_CHANNEL,
            key=job_id,
            event=event,
            only=(),
            to_others=False,
            tenant_id=tenant_id,
        )
    except Exception:
        logger.debug("pagebuilder: realtime broadcast skipped for job %s", job_id, exc_info=True)
        return False
