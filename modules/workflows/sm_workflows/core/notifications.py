"""Optional notifications integration for workflow approvals and run failures.

All imports from ``sm_notifications.contracts`` are guarded so ``sm_workflows``
runs cleanly when ``simple_module_notifications`` is not installed or not
mounted. Notification failures are logged and swallowed: they never break
workflow execution.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Final
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.core import constants
from sm_workflows.core.tenancy import DEFAULT_TENANT

__all__ = [
    "notify_approval_requested",
    "notify_run_failed",
    "register_notification_kinds",
]

logger = logging.getLogger(__name__)

_TENANT_ROLE_PREFIX: Final = "tenant:"
_MAX_RECIPIENTS: Final = 500
_MAX_TITLE: Final = 200
_MAX_BODY: Final = 2000
_MAX_DEDUPE_KEY: Final = 128


def _clean(text: str, limit: int) -> str:
    """Strip NUL bytes and cap length to the notifications contract limit."""
    return text.replace("\0", "")[:limit]


def _dedupe_key(*parts: str) -> str:
    """Build a deterministic dedupe key within the 128-character contract limit."""
    raw = ":".join(parts)
    if len(raw) <= _MAX_DEDUPE_KEY:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    prefix_len = _MAX_DEDUPE_KEY - len(digest) - 1
    return f"{raw[:prefix_len]}:{digest}"


def _format_failure_body(run_name: str, error: Mapping[str, Any] | None) -> str:
    if not error:
        return f"Workflow {run_name} failed."
    step = error.get("step")
    code = error.get("code")
    message = error.get("message")
    prefix = f"Step {step!r} failed" if step else f"Workflow {run_name} failed"
    if code and not step:
        prefix = f"{prefix} ({code})"
    if message:
        return f"{prefix}: {message}"
    return f"{prefix}."


def register_notification_kinds() -> bool:
    """Register workflow notification kinds when ``sm_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return False

    for kind in (
        NotificationKind(
            key=constants.NOTIF_KIND_APPROVAL_REQUESTED,
            label_key=constants.NOTIF_LABEL_KEY_APPROVAL_REQUESTED,
            label=constants.NOTIF_LABEL_APPROVAL_REQUESTED,
        ),
        NotificationKind(
            key=constants.NOTIF_KIND_RUN_FAILED,
            label_key=constants.NOTIF_LABEL_KEY_RUN_FAILED,
            label=constants.NOTIF_LABEL_RUN_FAILED,
        ),
    ):
        register_kind(kind)
    return True


def _parse_uuids(ids: Sequence[str]) -> list[uuid.UUID]:
    parsed: list[uuid.UUID] = []
    for raw in ids:
        try:
            parsed.append(uuid.UUID(raw))
        except ValueError:
            continue
    return parsed


async def _tenant_role_recipients(
    db: AsyncSession, tenant_id: str, tenant_role: str
) -> list[str]:
    try:
        from tenants.models import Membership
    except ImportError:
        return []
    try:
        async with db.begin_nested():
            stmt = (
                select(col(Membership.user_id))
                .where(
                    col(Membership.tenant_id) == tenant_id,
                    col(Membership.role) == tenant_role,
                )
                .order_by(col(Membership.user_id))
                .limit(_MAX_RECIPIENTS)
            )
            return list((await db.execute(stmt)).scalars().all())
    except Exception as exc:
        logger.warning(
            "workflows: could not resolve tenant role recipients (%s)", type(exc).__name__
        )
        return []


async def _platform_role_recipients(db: AsyncSession, tenant_id: str, role: str) -> list[str]:
    try:
        from users.models import Role, User, UserRole
    except ImportError:
        return []

    member_uuids: list[uuid.UUID] | None = None
    if tenant_id != DEFAULT_TENANT:
        try:
            from tenants.models import Membership
        except ImportError:
            return []
        try:
            async with db.begin_nested():
                member_stmt = select(col(Membership.user_id)).where(
                    col(Membership.tenant_id) == tenant_id
                )
                member_ids = list((await db.execute(member_stmt)).scalars().all())
        except Exception as exc:
            logger.warning(
                "workflows: could not resolve tenant members for role (%s)", type(exc).__name__
            )
            return []
        member_uuids = _parse_uuids(member_ids)
        if not member_uuids:
            return []

    try:
        async with db.begin_nested():
            stmt = (
                select(col(User.id))
                .join(UserRole, col(UserRole.user_id) == col(User.id))
                .join(Role, col(Role.id) == col(UserRole.role_id))
                .where(
                    col(Role.name) == role,
                    col(User.is_active).is_(True),
                    col(User.disabled_at).is_(None),
                )
                .order_by(col(User.id))
                .limit(_MAX_RECIPIENTS)
            )
            if member_uuids is not None:
                stmt = stmt.where(col(User.id).in_(member_uuids))
            rows = (await db.execute(stmt)).scalars().all()
            return [str(uid) for uid in rows]
    except Exception as exc:
        logger.warning("workflows: could not resolve role recipients (%s)", type(exc).__name__)
        return []


async def _resolve_role_recipients(db: AsyncSession, tenant_id: str, role: str) -> list[str]:
    if role.startswith(_TENANT_ROLE_PREFIX):
        return await _tenant_role_recipients(
            db, tenant_id, role.removeprefix(_TENANT_ROLE_PREFIX)
        )
    return await _platform_role_recipients(db, tenant_id, role)


async def _send(
    *,
    tenant_id: str,
    recipients: Sequence[str],
    kind: str,
    title: str,
    body: str,
    link: str,
    dedupe_key: str,
) -> bool:
    if not recipients:
        return False
    try:
        from sm_notifications.contracts import notify_in_worker
    except ImportError:
        return False

    register_notification_kinds()
    try:
        created = await notify_in_worker(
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


async def notify_approval_requested(
    db: AsyncSession,
    *,
    tenant_id: str,
    run_id: str,
    run_name: str,
    wait_name: str,
    token_id: int,
    user_id: str | None,
    role: str | None,
) -> bool:
    """Notify the assigned approver (or role holders) that a workflow wait is open."""
    if user_id is not None:
        recipients = [user_id]
    elif role is not None:
        recipients = await _resolve_role_recipients(db, tenant_id, role)
    else:
        return False
    return await _send(
        tenant_id=tenant_id,
        recipients=recipients,
        kind=constants.NOTIF_KIND_APPROVAL_REQUESTED,
        title=f"Approval requested: {run_name}",
        body=f"Workflow {run_name} is waiting for your decision on {wait_name}.",
        link=constants.INBOX_VIEW_PATH,
        dedupe_key=_dedupe_key("workflows:approval", run_id, wait_name, str(token_id)),
    )


async def notify_run_failed(
    *,
    tenant_id: str,
    run_id: str,
    run_name: str,
    fence: int,
    initiator_user_id: str | None,
    error: Mapping[str, Any] | None,
) -> bool:
    """Notify the run's initiator that the workflow run failed."""
    if not initiator_user_id:
        return False
    return await _send(
        tenant_id=tenant_id,
        recipients=[initiator_user_id],
        kind=constants.NOTIF_KIND_RUN_FAILED,
        title=f"Workflow failed: {run_name}",
        body=_format_failure_body(run_name, error),
        link=f"{constants.ADMIN_VIEW_PREFIX}/{quote(run_id, safe='')}",
        dedupe_key=_dedupe_key("workflows:failed", run_id, str(fence)),
    )


# Register kinds at import time so web processes and Celery workers know them.
register_notification_kinds()
