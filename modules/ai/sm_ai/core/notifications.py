"""Optional notifications integration for long-running AI and chat agent jobs.

Kinds are registered at import time (never in ``on_startup``) so Celery workers
and web processes share the same kind metadata. All calls are guarded against
``ImportError`` and runtime errors so notification failures never break AI runs.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from sm_ai.core import constants, tenancy

logger = logging.getLogger(__name__)

_MAX_TITLE_LEN = 200
_MAX_BODY_LEN = 2000
_MAX_DEDUPE_LEN = 128


def register_notification_kinds() -> bool:
    """Register AI notification kinds when ``simple_module_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return False

    register_kind(
        NotificationKind(
            key=constants.NOTIFICATION_KIND_JOB_FINISHED,
            label_key=constants.NOTIFICATION_KIND_JOB_FINISHED_LABEL_KEY,
            label=constants.NOTIFICATION_KIND_JOB_FINISHED_LABEL,
        )
    )
    register_kind(
        NotificationKind(
            key=constants.NOTIFICATION_KIND_JOB_FAILED,
            label_key=constants.NOTIFICATION_KIND_JOB_FAILED_LABEL_KEY,
            label=constants.NOTIFICATION_KIND_JOB_FAILED_LABEL,
        )
    )
    return True


def _sanitize_link(link: str | None) -> str | None:
    """Accept only relative paths starting with a single ``/``; drop unsafe values."""
    if not isinstance(link, str):
        return None
    cleaned = link.strip()
    if not cleaned or not cleaned.startswith("/") or cleaned.startswith("//"):
        return None
    if "://" in cleaned or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        return None
    return cleaned


def _clamp(value: str, limit: int) -> str:
    cleaned = value.replace("\0", "").strip()
    return cleaned[:limit] if len(cleaned) > limit else cleaned


def _should_notify(started: float, notify_after_seconds: float | None) -> bool:
    threshold = (
        constants.DEFAULT_LONG_RUN_NOTIFY_SECONDS
        if notify_after_seconds is None
        else notify_after_seconds
    )
    if threshold < 0:
        return False
    elapsed = max(0.0, time.monotonic() - started)
    return elapsed >= threshold


def _agent_label(prep: Any) -> str:
    title = str(getattr(prep, "agent_title", "") or "").strip()
    if title:
        return title
    agent_id = str(getattr(prep, "agent_id", "") or "").strip()
    if agent_id:
        return agent_id
    return "AI job"


async def _dispatch_notification(
    *,
    tenant_id: str,
    user_id: str,
    kind: str,
    title: str,
    body: str | None,
    link: str | None,
    dedupe_key: str,
    session_factory: Any = None,
) -> bool:
    recipient = user_id.strip() if isinstance(user_id, str) else ""
    if not recipient:
        return False
    if not tenancy.valid_tenant(tenant_id):
        return False

    try:
        from sm_notifications.contracts import notify, notify_in_worker
    except ImportError:
        return False

    safe_title = _clamp(title, _MAX_TITLE_LEN)
    if not safe_title:
        return False
    safe_body = _clamp(body, _MAX_BODY_LEN) if body is not None else None
    safe_link = _sanitize_link(link)
    safe_dedupe = _clamp(dedupe_key, _MAX_DEDUPE_LEN) or None

    try:
        from sm_ai.core import services

        register_notification_kinds()
        factory: Any = (
            session_factory if callable(session_factory) else services.current_session_factory()
        )
        if callable(factory):
            with tenancy.tenant_scope(tenant_id):
                session_cm: Any = factory()
                async with session_cm as db:
                    created = await notify(
                        db,
                        recipients=[recipient],
                        kind=kind,
                        title=safe_title,
                        body=safe_body,
                        link=safe_link,
                        dedupe_key=safe_dedupe,
                    )
                    await db.commit()
            return bool(created)
        created = await notify_in_worker(
            tenant_id=tenant_id,
            recipients=[recipient],
            kind=kind,
            title=safe_title,
            body=safe_body,
            link=safe_link,
            dedupe_key=safe_dedupe,
        )
        return bool(created)
    except Exception as exc:
        logger.warning(
            "ai.notifications: failed to send %s notification (%s)",
            kind,
            type(exc).__name__,
        )
        return False


async def notify_long_run_finished(
    prep: Any,
    *,
    result: Any,
    context: Any,
    started: float,
    session_factory: Any = None,
) -> bool:
    """Notify the initiating user when a long-running AI job finishes or pauses for approval."""
    if not _should_notify(started, getattr(prep, "notify_after_seconds", None)):
        return False
    label = _agent_label(prep)
    if getattr(result, "status", None) == "awaiting_approval":
        title = f"{label} is waiting for approval"
        body = "Your AI job paused and needs your approval to continue."
    else:
        title = f"{label} finished"
        body = "Your AI job has finished."
    run_id = str(getattr(prep, "run_id", "") or "")
    return await _dispatch_notification(
        tenant_id=str(getattr(context, "tenant_id", "") or ""),
        user_id=str(getattr(context, "user_id", "") or ""),
        kind=constants.NOTIFICATION_KIND_JOB_FINISHED,
        title=title,
        body=body,
        link=getattr(prep, "notification_link", None),
        dedupe_key=f"{constants.NOTIFICATION_KIND_JOB_FINISHED}:{run_id}",
        session_factory=session_factory,
    )


async def notify_long_run_failed(
    prep: Any,
    *,
    err: Any,
    context: Any,
    started: float,
    session_factory: Any = None,
) -> bool:
    """Notify the initiating user when a long-running AI job fails (excluding cancellation)."""
    if getattr(err, "code", None) == "cancelled":
        return False
    if not _should_notify(started, getattr(prep, "notify_after_seconds", None)):
        return False
    label = _agent_label(prep)
    detail = str(getattr(err, "message", "") or "").strip()
    run_id = str(getattr(prep, "run_id", "") or "")
    return await _dispatch_notification(
        tenant_id=str(getattr(context, "tenant_id", "") or ""),
        user_id=str(getattr(context, "user_id", "") or ""),
        kind=constants.NOTIFICATION_KIND_JOB_FAILED,
        title=f"{label} failed",
        body=detail or "Your AI job could not be completed.",
        link=getattr(prep, "notification_link", None),
        dedupe_key=f"{constants.NOTIFICATION_KIND_JOB_FAILED}:{run_id}",
        session_factory=session_factory,
    )


# Register kinds at import time so both web processes and Celery workers know them.
register_notification_kinds()
