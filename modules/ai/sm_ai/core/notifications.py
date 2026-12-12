"""Optional notifications integration for long-running AI and chat agent jobs.

Kinds are registered at import time (never in ``on_startup``) so Celery workers
and web processes share the same kind metadata. All calls are guarded against
``ImportError`` and runtime errors so notification failures never break AI runs.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from sm_ai.core import constants, services, tenancy
from sm_ai.core._notification_format import (
    MAX_BODY_LEN,
    MAX_TITLE_LEN,
    build_dedupe_key,
    build_failure_body,
    build_title,
    clean_text,
    configure_app,
    localized_text,
    notifications_available,
    resolve_notification_locale,
    sanitize_link,
)

if TYPE_CHECKING:
    from sm_ai.agents._lifecycle import PreparedRun
    from sm_ai.agents.types import AgentRuntimeError, AiRequestContext, AiRunResult

__all__ = [
    "configure_app",
    "notifications_available",
    "notify_long_run_failed",
    "notify_long_run_finished",
    "register_notification_kinds",
]

logger = logging.getLogger(__name__)

# Upper bound on best-effort notification I/O so stalled DB/worker writes never
# block completed runs or streaming terminal events indefinitely.
_DISPATCH_TIMEOUT_SECONDS = 5.0


def register_notification_kinds() -> bool:
    """Register AI notification kinds when ``simple_module_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return False

    try:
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
    except Exception as exc:
        logger.warning(
            "ai.notifications: failed to register notification kinds (%s)",
            type(exc).__name__,
        )
        return False
    return True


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


def _agent_label(prep: PreparedRun) -> str:
    title = prep.agent_title.strip()
    if title:
        return title
    return prep.agent_id.strip()


def _approval_occurrence(result: AiRunResult) -> str:
    tokens = sorted(
        (item.interrupt_id or item.tool_call_id).strip()
        for item in result.pending_approvals
        if (item.interrupt_id or item.tool_call_id).strip()
    )
    return ",".join(tokens) if tokens else "pending"


async def _dispatch_notification(
    *,
    tenant_id: str,
    user_id: str,
    kind: str,
    title: str,
    body: str | None,
    link: str | None,
    dedupe_key: str,
) -> bool:
    recipient = user_id.strip() if isinstance(user_id, str) else ""
    if not recipient or not tenancy.valid_tenant(tenant_id):
        return False
    if not notifications_available():
        return False

    try:
        from sm_notifications.contracts import notify, notify_in_worker
    except ImportError:
        return False

    safe_title = clean_text(title, MAX_TITLE_LEN)
    if not safe_title:
        return False
    safe_body = clean_text(body, MAX_BODY_LEN) if body is not None else None
    safe_link = sanitize_link(link)
    safe_dedupe = dedupe_key or None

    async def _send() -> bool:
        factory: Any = services.current_session_factory()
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

    try:
        return await asyncio.wait_for(_send(), timeout=_DISPATCH_TIMEOUT_SECONDS)
    except TimeoutError:
        logger.warning("ai.notifications: timed out sending %s notification", kind)
        return False
    except Exception as exc:
        logger.warning(
            "ai.notifications: failed to send %s notification (%s)",
            kind,
            type(exc).__name__,
        )
        return False


async def notify_long_run_finished(
    prep: PreparedRun,
    *,
    result: AiRunResult,
    context: AiRequestContext,
    started: float,
) -> bool:
    """Notify the initiating user when a long-running AI job finishes or pauses for approval."""
    if not _should_notify(started, prep.notify_after_seconds):
        return False
    locale = resolve_notification_locale(context.request_metadata)
    label = _agent_label(prep)
    if result.status == "awaiting_approval":
        title = build_title("approval_title", label, locale=locale)
        body = localized_text("approval_body", locale=locale)
        dedupe_key = build_dedupe_key(
            constants.NOTIFICATION_KIND_JOB_FINISHED,
            "approval",
            prep.run_id,
            _approval_occurrence(result),
        )
    else:
        title = build_title("finished_title", label, locale=locale)
        body = localized_text("finished_body", locale=locale)
        dedupe_key = build_dedupe_key(constants.NOTIFICATION_KIND_JOB_FINISHED, prep.run_id)
    return await _dispatch_notification(
        tenant_id=context.tenant_id,
        user_id=context.user_id,
        kind=constants.NOTIFICATION_KIND_JOB_FINISHED,
        title=title,
        body=body,
        link=prep.notification_link,
        dedupe_key=dedupe_key,
    )


async def notify_long_run_failed(
    prep: PreparedRun,
    *,
    err: AgentRuntimeError,
    context: AiRequestContext,
    started: float,
) -> bool:
    """Notify the initiating user when a long-running AI job fails (excluding cancellation)."""
    if err.code == "cancelled":
        return False
    if not _should_notify(started, prep.notify_after_seconds):
        return False
    locale = resolve_notification_locale(context.request_metadata)
    label = _agent_label(prep)
    return await _dispatch_notification(
        tenant_id=context.tenant_id,
        user_id=context.user_id,
        kind=constants.NOTIFICATION_KIND_JOB_FAILED,
        title=build_title("failed_title", label, locale=locale),
        body=build_failure_body(err.code, locale=locale),
        link=prep.notification_link,
        dedupe_key=build_dedupe_key(constants.NOTIFICATION_KIND_JOB_FAILED, prep.run_id),
    )


# Register kinds at import time so both web processes and Celery workers know them.
register_notification_kinds()
