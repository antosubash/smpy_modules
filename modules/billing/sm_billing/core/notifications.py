"""Optional notifications for billing payment failures and ending subscriptions."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Final

from simple_module_core.access.user_directory import chunked
from simple_module_db import tenant_context

from sm_billing.core import constants as c
from sm_billing.core import subjects
from sm_billing.core._notification_format import (
    NotificationPayload,
    Transitions,
    build_ending_payload,
    build_payment_failed_payload,
    localized_text,
    notification_locale,
)
from sm_billing.core.notification_recipients import resolve_recipients
from sm_billing.metering.periods import as_utc
from sm_billing.models import Plan, Subscription

if TYPE_CHECKING:
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_MAX_RECIPIENTS: Final = 500
_PAYMENT_FAILED_STATUSES: Final = frozenset(
    {c.SubscriptionStatus.PAST_DUE, c.SubscriptionStatus.UNPAID}
)
# Provider statuses folded into UNPAID / CANCELED for entitlement handling, but not
# payment failures or paid subscription cancellations.
_FOLDED_NON_PAYMENT_FAILURE: Final = frozenset({"paused"})
_FOLDED_ABANDONED_CHECKOUT: Final = frozenset({"incomplete_expired"})


@dataclass(frozen=True)
class SubscriptionState:
    """Snapshot of the subscription fields relevant to notifications before sync."""

    status: str | None = None
    cancel_at_period_end: bool = False
    provider_subscription_id: str | None = None
    current_period_end: datetime | None = None

    @classmethod
    def from_subscription(cls, sub: Subscription | None) -> SubscriptionState:
        if sub is None:
            return cls()
        return cls(
            status=sub.status,
            cancel_at_period_end=sub.cancel_at_period_end,
            provider_subscription_id=sub.provider_subscription_id,
            current_period_end=sub.current_period_end,
        )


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


def _same_instant(a: datetime | None, b: datetime | None) -> bool:
    if a is None or b is None:
        return a is b
    return as_utc(a) == as_utc(b)


async def _plan_name(db: AsyncSession, app: FastAPI, plan_id: int, *, locale: str) -> str:
    async with db.begin_nested():
        plan = await db.get(Plan, plan_id)
    if plan is not None and plan.name:
        return plan.name
    return localized_text(app, "fallback_plan", locale=locale)


def _transitions(
    sub: Subscription,
    previous: SubscriptionState,
    *,
    provider_status: str | None,
) -> Transitions:
    """Classify notification-worthy transitions for ``sub``."""
    same_sub = previous.provider_subscription_id == sub.provider_subscription_id
    payment_failed = (
        sub.status in _PAYMENT_FAILED_STATUSES
        and provider_status not in _FOLDED_NON_PAYMENT_FAILURE
        and (previous.status != sub.status or not same_sub)
    )
    canceled = (
        sub.status == c.SubscriptionStatus.CANCELED
        and provider_status not in _FOLDED_ABANDONED_CHECKOUT
        and (previous.status != c.SubscriptionStatus.CANCELED or not same_sub)
    )
    scheduled_end = (
        sub.status != c.SubscriptionStatus.CANCELED
        and sub.cancel_at_period_end
        and (
            not previous.cancel_at_period_end
            or not same_sub
            or not _same_instant(previous.current_period_end, sub.current_period_end)
        )
    )
    return Transitions(
        payment_failed=payment_failed,
        canceled=canceled,
        scheduled_end=scheduled_end,
    )


async def notify_subscription_change(
    db: AsyncSession,
    app: FastAPI,
    sub: Subscription,
    *,
    previous: SubscriptionState,
    provider_status: str | None = None,
) -> None:
    """Emit billing notifications for payment failures and ending subscriptions.

    Best-effort: all notification database reads and writes run inside savepoints
    with isolated exception handling so notification errors never break webhook
    processing or subscription sync.
    """
    if getattr(app.state, c.NOTIF_STATE_ATTR, None) is None:
        return
    try:
        from sm_notifications.contracts import notify
    except ImportError:
        return

    transitions = _transitions(sub, previous, provider_status=provider_status)
    if not transitions.any:
        return

    try:
        resolved = await resolve_recipients(db, app, sub.tenant_id)
        if not resolved.user_ids:
            return
        locale = notification_locale(app)
    except Exception:
        logger.warning(
            "billing: failed to resolve notification recipients for %s",
            sub.tenant_id,
            exc_info=True,
        )
        return

    payloads: list[NotificationPayload] = []
    if transitions.payment_failed:
        try:
            payloads.append(build_payment_failed_payload(app, sub, locale=locale))
        except Exception:
            logger.warning(
                "billing: failed to prepare payment_failed notification for %s",
                sub.tenant_id,
                exc_info=True,
            )
    if transitions.needs_plan_name:
        try:
            plan_name = await _plan_name(db, app, sub.plan_id, locale=locale)
            payloads.append(
                build_ending_payload(
                    app, sub, canceled=transitions.canceled, plan_name=plan_name, locale=locale
                )
            )
        except Exception:
            logger.warning(
                "billing: failed to prepare subscription_ending notification for %s",
                sub.tenant_id,
                exc_info=True,
            )

    notif_tenant = subjects.host_tenant(sub.tenant_id, app)
    for payload in payloads:
        for batch in chunked(resolved.user_ids, _MAX_RECIPIENTS):
            try:
                async with db.begin_nested():
                    with tenant_context(notif_tenant):
                        await notify(
                            db,
                            recipients=batch,
                            kind=payload.kind,
                            title=payload.title,
                            body=payload.body,
                            link=resolved.link,
                            dedupe_key=payload.dedupe_key,
                        )
            except Exception:
                logger.warning(
                    "billing: failed to send %s notification for %s",
                    payload.kind,
                    sub.tenant_id,
                    exc_info=True,
                )


register_notification_kinds()
