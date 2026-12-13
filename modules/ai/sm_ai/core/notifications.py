"""Optional notifications integration for long-running AI and chat agent jobs.

Kinds are registered at import time (never in ``on_startup``) so Celery workers
and web processes share the same kind metadata. All calls are guarded against
``ImportError`` and runtime errors so notification failures never break AI runs.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from sm_ai.core import constants, tenancy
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

# Upper bound on best-effort notification work (locale resolution + DB/worker I/O)
# so stalled writes never block completed runs or streaming terminal events indefinitely.
_DISPATCH_TIMEOUT_SECONDS = 5.0


def register_notification_kinds() -> bool:
    """Register AI notification kinds when ``simple_module_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind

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
    except ImportError:
        return False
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


def _resolve_link(prep: PreparedRun) -> str | None:
    if prep.notification_link is not None:
        return sanitize_link(prep.notification_link)
    if prep.thread_id and prep.thread_url_builder is not None:
        try:
            return sanitize_link(prep.thread_url_builder(prep.thread_id))
        except Exception:
            return None
    return None


def _approval_tokens(result: AiRunResult) -> tuple[str, ...]:
    tokens = sorted(
        (item.interrupt_id or item.tool_call_id).strip()
        for item in result.pending_approvals
        if (item.interrupt_id or item.tool_call_id).strip()
    )
    return tuple(tokens) if tokens else ("pending",)


async def _dispatch_notification(
    prep: PreparedRun,
    *,
    context: AiRequestContext,
    kind: str,
    dedupe_key: str,
    build_copy: Callable[[str], tuple[str, str]],
) -> bool:
    recipient = context.user_id.strip() if isinstance(context.user_id, str) else ""
    if not recipient or not tenancy.valid_tenant(context.tenant_id):
        return False
    if not notifications_available():
        return False

    try:
        from sm_notifications.contracts import notify, notify_in_worker
    except ImportError:
        return False

    async def _prepare_and_send() -> bool:
        locale = await resolve_notification_locale(context.request_metadata)
        raw_title, raw_body = build_copy(locale)
        safe_title = clean_text(raw_title, MAX_TITLE_LEN)
        if not safe_title:
            return False
        safe_body = clean_text(raw_body, MAX_BODY_LEN)
        safe_link = _resolve_link(prep)
        safe_dedupe = dedupe_key or None

        from sm_ai.core import services

        factory: Any = services.current_session_factory()
        if callable(factory):
            with tenancy.tenant_scope(context.tenant_id):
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
            tenant_id=context.tenant_id,
            recipients=[recipient],
            kind=kind,
            title=safe_title,
            body=safe_body,
            link=safe_link,
            dedupe_key=safe_dedupe,
        )
        return bool(created)

    try:
        return await asyncio.wait_for(_prepare_and_send(), timeout=_DISPATCH_TIMEOUT_SECONDS)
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
    try:
        if not _should_notify(started, prep.notify_after_seconds):
            return False
        label = _agent_label(prep)
        if result.status == "awaiting_approval":
            dedupe_key = build_dedupe_key(
                constants.NOTIFICATION_KIND_JOB_FINISHED,
                "approval",
                prep.run_id,
                *_approval_tokens(result),
            )

            def _copy(locale: str) -> tuple[str, str]:
                return (
                    build_title("approval_title", label, locale=locale),
                    localized_text("approval_body", locale=locale),
                )
        else:
            dedupe_key = build_dedupe_key(
                constants.NOTIFICATION_KIND_JOB_FINISHED, "completed", prep.run_id
            )

            def _copy(locale: str) -> tuple[str, str]:
                return (
                    build_title("finished_title", label, locale=locale),
                    localized_text("finished_body", locale=locale),
                )

        return await _dispatch_notification(
            prep,
            context=context,
            kind=constants.NOTIFICATION_KIND_JOB_FINISHED,
            dedupe_key=dedupe_key,
            build_copy=_copy,
        )
    except Exception as exc:
        logger.warning(
            "ai.notifications: failed preparing finished notification (%s)",
            type(exc).__name__,
        )
        return False


async def notify_long_run_failed(
    prep: PreparedRun,
    *,
    err: AgentRuntimeError,
    context: AiRequestContext,
    started: float,
) -> bool:
    """Notify the initiating user when a long-running AI job fails (excluding cancellation)."""
    try:
        if err.code == "cancelled":
            return False
        if not _should_notify(started, prep.notify_after_seconds):
            return False
        label = _agent_label(prep)
        dedupe_key = build_dedupe_key(constants.NOTIFICATION_KIND_JOB_FAILED, "failed", prep.run_id)
        return await _dispatch_notification(
            prep,
            context=context,
            kind=constants.NOTIFICATION_KIND_JOB_FAILED,
            dedupe_key=dedupe_key,
            build_copy=lambda locale: (
                build_title("failed_title", label, locale=locale),
                build_failure_body(err.code, locale=locale),
            ),
        )
    except Exception as exc:
        logger.warning(
            "ai.notifications: failed preparing failed notification (%s)",
            type(exc).__name__,
        )
        return False


# Register kinds at import time so both web processes and Celery workers know them.
register_notification_kinds()
