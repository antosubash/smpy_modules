"""Optional notifications integration for workflow approvals and run failures.

All imports from ``sm_notifications.contracts`` are guarded so ``sm_workflows``
runs cleanly when ``simple_module_notifications`` is not installed. Runtime
notification failures are logged and swallowed: they never break execution.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from typing import Any, Final
from urllib.parse import quote

from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.core import constants as c
from sm_workflows.core.notification_recipients import can_view_run, iter_approval_recipient_batches
from sm_workflows.core.status import RunStatus, StepKind, StepStatus
from sm_workflows.models import WorkflowRun, WorkflowStep, WorkflowToken

__all__ = [
    "LocalNotifier",
    "notifications_available",
    "notify_approval_requested",
    "notify_parked_approval",
    "notify_run_failed",
    "register_notification_kinds",
    "set_local_notifier",
]

logger = logging.getLogger(__name__)

_MAX_RECIPIENTS: Final = 500
_MAX_TITLE: Final = 200
_MAX_BODY: Final = 2000
_MAX_DEDUPE_KEY: Final = 128

LocalNotifier = Callable[..., Awaitable[Sequence[Any]]]
_local_notifier: LocalNotifier | None = None


def set_local_notifier(fn: LocalNotifier | None) -> LocalNotifier | None:
    """Route workflow notifications through ``fn`` in-process (used by ``WorkflowTestRunner``)."""
    global _local_notifier
    previous, _local_notifier = _local_notifier, fn
    return previous


def _clean(text: str, limit: int) -> str:
    return text.replace("\0", "")[:limit]


def _dedupe_key(*parts: str) -> str:
    raw = ":".join(parts)
    if len(raw) <= _MAX_DEDUPE_KEY:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"{raw[: _MAX_DEDUPE_KEY - len(digest) - 1]}:{digest}"


def _format_failure_body(run_name: str, error: Mapping[str, Any] | None) -> str:
    """Build a safe failure summary without disclosing raw exception messages."""
    if not error:
        return f"Workflow {run_name} failed."
    step, code = error.get("step"), error.get("code")
    prefix = f"Step {step!r} failed" if step else f"Workflow {run_name} failed"
    return f"{prefix} ({code})." if code else f"{prefix}."


def notifications_available() -> bool:
    """Return True when ``sm_notifications.contracts.notify_in_worker`` can be imported."""
    try:
        from sm_notifications.contracts import notify_in_worker as _notify  # noqa: F401
    except ImportError:
        return False
    return True


def register_notification_kinds() -> bool:
    """Register workflow notification kinds when ``sm_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return False
    kinds = (
        (
            c.NOTIF_KIND_APPROVAL_REQUESTED,
            c.NOTIF_LABEL_KEY_APPROVAL_REQUESTED,
            c.NOTIF_LABEL_APPROVAL_REQUESTED,
        ),
        (c.NOTIF_KIND_RUN_FAILED, c.NOTIF_LABEL_KEY_RUN_FAILED, c.NOTIF_LABEL_RUN_FAILED),
    )
    try:
        for key, label_key, label in kinds:
            register_kind(NotificationKind(key=key, label_key=label_key, label=label))
    except Exception as exc:
        logger.warning("workflows: failed to register notification kinds (%s)", type(exc).__name__)
        return False
    return True


async def _send(
    *,
    tenant_id: str,
    recipients: Sequence[str],
    kind: str,
    title: str,
    body: str,
    link: str | None,
    dedupe_key: str,
) -> bool:
    if not recipients:
        return False
    sender = _local_notifier
    if sender is None:
        try:
            from sm_notifications.contracts import notify_in_worker as sender
        except ImportError:
            return False
    try:
        created = await sender(
            tenant_id=tenant_id,
            recipients=recipients,
            kind=kind,
            title=_clean(title, _MAX_TITLE),
            body=_clean(body, _MAX_BODY),
            link=link,
            dedupe_key=dedupe_key,
        )
    except Exception as exc:
        logger.warning("workflows: failed to send %s notification (%s)", kind, type(exc).__name__)
        return False
    return bool(created)


async def _open_wait_binding(
    db: AsyncSession, run_id: str, wait_name: str, occurrence_id: str | None
) -> tuple[int, str | None, str | None] | None:
    """Atomically verify the run, waiting step, and bound token are still open and unexpired."""
    now = utcnow()
    t_id, t_user, t_role = (
        col(WorkflowToken.id),
        col(WorkflowToken.user_id),
        col(WorkflowToken.role),
    )
    stmt = (
        select(t_id, t_user, t_role, col(WorkflowStep.output))
        .join(WorkflowRun, col(WorkflowRun.id) == col(WorkflowToken.run_id))
        .join(
            WorkflowStep,
            (col(WorkflowStep.run_id) == col(WorkflowToken.run_id))
            & (col(WorkflowStep.name) == col(WorkflowToken.name)),
        )
        .where(
            col(WorkflowToken.run_id) == run_id,
            col(WorkflowToken.name) == wait_name,
            col(WorkflowToken.consumed_at).is_(None),
            col(WorkflowToken.expires_at) > now,
            col(WorkflowRun.status) == RunStatus.WAITING.value,
            (col(WorkflowRun.wake_at).is_(None)) | (col(WorkflowRun.wake_at) > now),
            col(WorkflowStep.kind) == StepKind.WAIT.value,
            col(WorkflowStep.status) == StepStatus.WAITING.value,
        )
        .limit(1)
    )
    row = (await db.execute(stmt)).first()
    if row is None:
        return None
    token_id, user_id, role, step_output = row
    if (user_id is None and role is None) or (
        occurrence_id is not None and (step_output or {}).get("wait_id") != occurrence_id
    ):
        return None
    return token_id, user_id, role


async def notify_approval_requested(
    db: AsyncSession,
    *,
    tenant_id: str,
    run_id: str,
    run_name: str,
    wait_name: str,
    occurrence_id: str,
    user_id: str | None,
    role: str | None,
    still_open: Callable[[], Awaitable[bool]] | None = None,
) -> bool:
    """Notify the assigned approver (or eligible role holders) that a wait is open."""
    if not notifications_available() or (user_id is None and role is None):
        return False
    sent_any = False
    key = _dedupe_key("workflows:approval", run_id, wait_name, occurrence_id)
    title = f"Approval requested: {run_name}"
    body = f"Workflow {run_name} is waiting for your decision on {wait_name}."
    async for batch in iter_approval_recipient_batches(
        db, tenant_id, user_id=user_id, role=role, batch_size=_MAX_RECIPIENTS
    ):
        if still_open is not None and not await still_open():
            break
        if await _send(
            tenant_id=tenant_id,
            recipients=batch,
            kind=c.NOTIF_KIND_APPROVAL_REQUESTED,
            title=title,
            body=body,
            link=c.INBOX_VIEW_PATH,
            dedupe_key=key,
        ):
            sent_any = True
    return sent_any


async def notify_parked_approval(
    db: AsyncSession,
    *,
    tenant_id: str,
    run_id: str,
    run_name: str,
    wait_name: str,
    occurrence_id: str | None,
) -> bool:
    """Verify a newly parked wait is still open and bound, then notify approvers."""
    if not notifications_available():
        return False
    try:
        binding = await _open_wait_binding(db, run_id, wait_name, occurrence_id)
        if binding is None:
            await db.rollback()
            return False
        token_id, user_id, role = binding

        async def _check_open() -> bool:
            await db.rollback()
            return await _open_wait_binding(db, run_id, wait_name, occurrence_id) is not None

        sent = await notify_approval_requested(
            db,
            tenant_id=tenant_id,
            run_id=run_id,
            run_name=run_name,
            wait_name=wait_name,
            occurrence_id=occurrence_id or str(token_id),
            user_id=user_id,
            role=role,
            still_open=_check_open,
        )
        await db.rollback()
        return sent
    except Exception as exc:
        logger.warning(
            "workflows: approval dispatch failed for %s/%s (%s)",
            run_id,
            wait_name,
            type(exc).__name__,
        )
        with suppress(Exception):
            await db.rollback()
        return False


async def notify_run_failed(
    db: AsyncSession | None = None,
    *,
    tenant_id: str,
    run_id: str,
    run_name: str,
    fence: int,
    initiator_user_id: str | None,
    error: Mapping[str, Any] | None,
) -> bool:
    """Notify the run's initiator that the workflow run failed."""
    if not initiator_user_id or not notifications_available():
        return False
    link = (
        f"{c.ADMIN_VIEW_PREFIX}/{quote(run_id, safe='')}"
        if await can_view_run(db, tenant_id, initiator_user_id)
        else None
    )
    return await _send(
        tenant_id=tenant_id,
        recipients=[initiator_user_id],
        kind=c.NOTIF_KIND_RUN_FAILED,
        title=f"Workflow failed: {run_name}",
        body=_format_failure_body(run_name, error),
        link=link,
        dedupe_key=_dedupe_key("workflows:failed", run_id, str(fence)),
    )


# Register kinds once at import time so web processes and Celery workers know them.
register_notification_kinds()
