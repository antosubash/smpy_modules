"""Optional notifications for billing payment failures and ending subscriptions."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING, Final

from simple_module_db import tenant_context
from simple_module_db.scoping.tenancy import DEFAULT_TENANT_ID
from simple_module_hosting.pipeline.tenancy import single_tenant_id
from sqlalchemy import or_, select
from sqlmodel import col
from tenants.models import Membership
from users.core.constants import ADMIN_ROLE_NAME
from users.models import Role, User, UserRole

from sm_billing.core import constants as c
from sm_billing.core import subjects
from sm_billing.models import Plan, Subscription
from sm_billing.subscriptions.lifecycle import is_multi_tenant

if TYPE_CHECKING:
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_DEDUPE_KEY_MAX: Final = 128
_PAYMENT_FAILED_STATUSES: Final = frozenset(
    {c.SubscriptionStatus.PAST_DUE, c.SubscriptionStatus.UNPAID}
)


@dataclass(frozen=True)
class SubscriptionState:
    """Snapshot of the subscription fields relevant to notifications before sync."""

    status: str | None = None
    cancel_at_period_end: bool = False
    provider_subscription_id: str | None = None

    @classmethod
    def from_subscription(cls, sub: Subscription | None) -> SubscriptionState:
        if sub is None:
            return cls()
        return cls(
            status=sub.status,
            cancel_at_period_end=sub.cancel_at_period_end,
            provider_subscription_id=sub.provider_subscription_id,
        )


@dataclass(frozen=True)
class _NotificationPayload:
    kind: str
    title: str
    body: str
    dedupe_key: str


def register_notification_kinds() -> bool:
    """Register billing notification kinds when ``simple_module_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return False
    register_kind(
        NotificationKind(
            key=c.NOTIF_KIND_PAYMENT_FAILED,
            label_key=c.NOTIF_LABEL_PAYMENT_FAILED,
            label="Payment failed",
            digestible=False,
        )
    )
    register_kind(
        NotificationKind(
            key=c.NOTIF_KIND_SUBSCRIPTION_ENDING,
            label_key=c.NOTIF_LABEL_SUBSCRIPTION_ENDING,
            label="Subscription ending",
            digestible=False,
        )
    )
    return True


def _notification_tenant(subject: str, app: FastAPI) -> str:
    """Resolve the notifications tenant scope for a billing subject."""
    if subjects.kind(subject) == c.SUBJECT_MODE_USER:
        return single_tenant_id(app)
    return subjects.tenant_of(subject)


def _dedupe_key(event: str, sub: Subscription, detail: str) -> str:
    """Deterministic dedupe key for webhook retries and reconcile passes."""
    sub_ref = sub.provider_subscription_id or sub.tenant_id
    period_ts = (
        str(int(sub.current_period_end.timestamp())) if sub.current_period_end is not None else "0"
    )
    raw = f"billing:{event}:{sub_ref}:{period_ts}:{detail}"
    if len(raw) <= _DEDUPE_KEY_MAX:
        return raw
    digest = sha256(raw.encode()).hexdigest()[:32]
    return f"billing:{event}:{digest}"


async def _resolve_recipients(db: AsyncSession, app: FastAPI, subject: str) -> list[str]:
    """Resolve user IDs to notify for ``subject``."""
    if subjects.kind(subject) == c.SUBJECT_MODE_USER:
        uid = subjects.user_uuid(subject)
        if uid is None:
            return []
        user = await db.get(User, uid)
        if user is None or not user.is_active:
            return []
        return [str(uid)]

    owner_rows = (
        await db.execute(
            select(col(Membership.user_id)).where(
                col(Membership.tenant_id) == subject,
                col(Membership.role) == c.TENANT_ROLE_OWNER,
            )
        )
    ).scalars().all()
    owners = list(dict.fromkeys(str(uid) for uid in owner_rows if uid))
    if owners:
        return owners

    # Single-tenant hosts often have no ``tenants_membership`` rows for ``"default"``;
    # fall back to active platform administrators. Never fall back in multi-tenant mode.
    if subject != DEFAULT_TENANT_ID or is_multi_tenant(app):
        return []

    admin_role_users = (
        select(col(UserRole.user_id))
        .join(Role, col(Role.id) == col(UserRole.role_id))
        .where(col(Role.name) == ADMIN_ROLE_NAME)
    )
    admin_rows = (
        await db.execute(
            select(col(User.id)).where(
                col(User.is_active).is_(True),
                or_(col(User.is_superuser).is_(True), col(User.id).in_(admin_role_users)),
            )
        )
    ).scalars().all()
    return list(dict.fromkeys(str(uid) for uid in admin_rows))


async def _plan_name(db: AsyncSession, plan_id: int) -> str:
    plan = await db.get(Plan, plan_id)
    return plan.name if plan is not None and plan.name else "paid"


def _transitions(sub: Subscription, previous: SubscriptionState) -> tuple[bool, bool, bool]:
    """Return ``(payment_failed, canceled, scheduled_end)`` transition flags."""
    payment_failed = sub.status in _PAYMENT_FAILED_STATUSES and previous.status != sub.status
    canceled = (
        sub.status == c.SubscriptionStatus.CANCELED
        and previous.status != c.SubscriptionStatus.CANCELED
    )
    scheduled_end = (
        sub.status != c.SubscriptionStatus.CANCELED
        and sub.cancel_at_period_end
        and (
            not previous.cancel_at_period_end
            or previous.provider_subscription_id != sub.provider_subscription_id
        )
    )
    return payment_failed, canceled, scheduled_end


def _build_payloads(
    sub: Subscription,
    *,
    flags: tuple[bool, bool, bool],
    plan_name: str,
) -> list[_NotificationPayload]:
    payment_failed, canceled, scheduled_end = flags
    payloads: list[_NotificationPayload] = []

    if payment_failed:
        if sub.status == c.SubscriptionStatus.UNPAID and sub.suspended_by_billing:
            body = (
                "Your subscription is unpaid and access has been suspended. "
                "Update your payment method to restore access."
            )
        elif sub.status == c.SubscriptionStatus.UNPAID:
            body = "Your subscription is unpaid. Update your payment method to keep your plan."
        else:
            body = "Your last payment failed. Update your payment method to avoid losing your plan."
        payloads.append(
            _NotificationPayload(
                kind=c.NOTIF_KIND_PAYMENT_FAILED,
                title="Payment failed",
                body=body,
                dedupe_key=_dedupe_key("payment_failed", sub, sub.status),
            )
        )

    if canceled:
        payloads.append(
            _NotificationPayload(
                kind=c.NOTIF_KIND_SUBSCRIPTION_ENDING,
                title="Subscription ended",
                body=(
                    f"Your {plan_name} subscription has ended. "
                    "Your account is now on the default plan."
                ),
                dedupe_key=_dedupe_key("subscription_ending", sub, "canceled"),
            )
        )
    elif scheduled_end:
        if sub.current_period_end is not None:
            end_date = sub.current_period_end.strftime("%Y-%m-%d")
            body = f"Your {plan_name} subscription will end on {end_date}."
        else:
            body = (
                f"Your {plan_name} subscription is scheduled to end at the end of the "
                "current billing period."
            )
        payloads.append(
            _NotificationPayload(
                kind=c.NOTIF_KIND_SUBSCRIPTION_ENDING,
                title="Subscription scheduled to end",
                body=body,
                dedupe_key=_dedupe_key("subscription_ending", sub, "scheduled"),
            )
        )

    return payloads


async def notify_subscription_change(
    db: AsyncSession,
    app: FastAPI,
    sub: Subscription,
    *,
    previous: SubscriptionState,
) -> None:
    """Emit billing notifications for payment failures and ending subscriptions.

    Best-effort: guarded by a savepoint and exception handler so notification
    errors never break webhook processing or subscription sync.
    """
    if getattr(app.state, c.NOTIF_STATE_ATTR, None) is None:
        return
    try:
        from sm_notifications.contracts import notify
    except ImportError:
        return

    flags = _transitions(sub, previous)
    if not any(flags):
        return

    try:
        recipients = await _resolve_recipients(db, app, sub.tenant_id)
        if not recipients:
            return
        plan_name = await _plan_name(db, sub.plan_id) if (flags[1] or flags[2]) else ""
        payloads = _build_payloads(sub, flags=flags, plan_name=plan_name)
        notif_tenant = _notification_tenant(sub.tenant_id, app)
        for payload in payloads:
            async with db.begin_nested():
                with tenant_context(notif_tenant):
                    await notify(
                        db,
                        recipients=recipients,
                        kind=payload.kind,
                        title=payload.title,
                        body=payload.body,
                        link=c.MENU_URL,
                        dedupe_key=payload.dedupe_key,
                    )
    except Exception:
        logger.warning(
            "billing: failed to send subscription notification for %s",
            sub.tenant_id,
            exc_info=True,
        )


register_notification_kinds()
