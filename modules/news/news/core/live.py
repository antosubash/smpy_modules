"""Optional realtime progress notifications for news background jobs."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from simple_module_core.access.resources import ACTION_VIEW, ResourcePrincipal
from sqlalchemy import false

from news.core import constants
from news.core.tenancy import resolve_admin, tenant_scope
from news.models import ArticleTranslationJob

logger = logging.getLogger(__name__)

_MAX_JOB_ID_LEN = 18


class TranslationJobPolicy:
    """``ResourcePolicy`` for :class:`ArticleTranslationJob` realtime subscriptions.

    Mirrors :mod:`news.web.endpoints.api.translation_jobs`: only authenticated
    editors holding ``news.edit`` may watch an article translation job.
    """

    def filter(self, principal: ResourcePrincipal, action: str, stmt: Any) -> Any:
        if action != ACTION_VIEW or principal.user_id is None:
            return stmt.where(false())
        if principal.has(constants.PERM_EDIT):
            return stmt
        return stmt.where(false())

    def can(self, principal: ResourcePrincipal, action: str, obj: Any) -> bool:
        if action != ACTION_VIEW or principal.user_id is None or obj is None:
            return False
        return principal.has(constants.PERM_EDIT)


TRANSLATION_JOB_POLICY = TranslationJobPolicy()


async def authorize_translation_job(
    request: Request,
    principal: ResourcePrincipal,
    key: str | None,
) -> bool:
    """Authorize a browser SSE subscription to ``news.translation_job:<job_id>``."""
    if (
        key is None
        or len(key) > _MAX_JOB_ID_LEN
        or not key.isdigit()
        or principal.user_id is None
        or not principal.has(constants.PERM_EDIT)
    ):
        return False
    job_id = int(key)
    if job_id <= 0:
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
            job = await db.get(ArticleTranslationJob, job_id)
    if job is None:
        return False
    return TRANSLATION_JOB_POLICY.can(principal, ACTION_VIEW, job)


def register_realtime_channel(app: FastAPI) -> bool:
    """Register news channels when ``simple_module_realtime`` is installed and mounted."""
    try:
        from sm_realtime.contracts import ChannelSpec, register_channel
    except ImportError:
        return False
    if getattr(app.state, "sm_realtime", None) is None:
        return False
    spec = ChannelSpec(
        name=constants.REALTIME_TRANSLATION_CHANNEL,
        authorize=authorize_translation_job,
    )
    try:
        register_channel(app, spec)
    except ValueError:
        # Idempotent across in-process lifespan restarts.
        return True
    return True


def broadcast_translation_job_sync(
    job_id: int,
    *,
    event: str = constants.REALTIME_EVENT_PROGRESS,
    tenant_id: str | None = None,
) -> bool:
    """Best-effort sync realtime notification for article translation Celery workers."""
    try:
        from sm_realtime.contracts import broadcast_sync
    except ImportError:
        return False
    try:
        return broadcast_sync(
            constants.REALTIME_TRANSLATION_CHANNEL,
            key=str(job_id),
            event=event,
            only=(),
            to_others=False,
            tenant_id=tenant_id,
        )
    except Exception:
        logger.debug("news: realtime broadcast skipped for job %s", job_id, exc_info=True)
        return False
