"""CRUD operations for a user's Web Push subscriptions (tenant- and user-scoped)."""

from __future__ import annotations

import uuid
from typing import Any

from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import mark_written
from sqlalchemy import delete, func, select
from sqlmodel import col

from sm_notifications.core import constants
from sm_notifications.core.tenancy import bound_tenant
from sm_notifications.delivery.push_crypto import validate_push_keys
from sm_notifications.delivery.push_transport import validate_push_endpoint
from sm_notifications.models.push_subscription import PushSubscription, endpoint_hash


class PushSubscriptionLimitError(Exception):
    """Raised when a user tries to add more than ``MAX_PUSH_SUBSCRIPTIONS_PER_USER`` devices."""


async def count_for_user(db: Any, user_id: str) -> int:
    """Return the number of active push subscriptions for ``user_id`` in the bound tenant."""
    total = await db.scalar(
        select(func.count())
        .select_from(PushSubscription)
        .where(col(PushSubscription.user_id) == user_id)
    )
    return int(total or 0)


async def list_for_user(db: Any, user_id: str) -> list[dict[str, Any]]:
    """Return ``user_id``'s subscriptions in the bound tenant (never exposing key material)."""
    rows = (
        await db.execute(
            select(PushSubscription)
            .where(col(PushSubscription.user_id) == user_id)
            .order_by(col(PushSubscription.created_at).desc(), col(PushSubscription.id).desc())
        )
    ).scalars().all()
    return [
        {
            "id": str(row.id),
            "endpoint": row.endpoint,
            "user_agent": row.user_agent,
            "created_at": row.created_at.isoformat(),
            "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
        }
        for row in rows
    ]


async def upsert_subscription(
    db: Any,
    user_id: str,
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
    user_agent: str | None = None,
) -> dict[str, Any]:
    """Validate and create or update one push subscription for ``user_id``."""
    clean_endpoint = validate_push_endpoint(endpoint)
    validate_push_keys(p256dh, auth)
    ep_hash = endpoint_hash(clean_endpoint)
    ua = (user_agent or "").strip()[: constants.PUSH_UA_LEN] or None
    now = utcnow()

    existing = (
        await db.execute(
            select(PushSubscription).where(
                col(PushSubscription.user_id) == user_id,
                col(PushSubscription.endpoint_hash) == ep_hash,
            )
        )
    ).scalar_one_or_none()

    if existing is not None:
        existing.endpoint = clean_endpoint
        existing.p256dh = p256dh.strip()
        existing.auth = auth.strip()
        if ua is not None:
            existing.user_agent = ua
        existing.last_used_at = now
        await db.flush()
        return {
            "id": str(existing.id),
            "endpoint": existing.endpoint,
            "user_agent": existing.user_agent,
            "created_at": existing.created_at.isoformat(),
            "last_used_at": existing.last_used_at.isoformat() if existing.last_used_at else None,
        }

    current_count = await count_for_user(db, user_id)
    if current_count >= constants.MAX_PUSH_SUBSCRIPTIONS_PER_USER:
        raise PushSubscriptionLimitError(
            f"At most {constants.MAX_PUSH_SUBSCRIPTIONS_PER_USER} push devices per user"
        )

    sub = PushSubscription(
        tenant_id=bound_tenant(),
        user_id=user_id,
        endpoint=clean_endpoint,
        endpoint_hash=ep_hash,
        p256dh=p256dh.strip(),
        auth=auth.strip(),
        user_agent=ua,
        created_at=now,
    )
    db.add(sub)
    await db.flush()
    return {
        "id": str(sub.id),
        "endpoint": sub.endpoint,
        "user_agent": sub.user_agent,
        "created_at": sub.created_at.isoformat(),
        "last_used_at": None,
    }


async def delete_by_endpoint(db: Any, user_id: str, endpoint: str) -> bool:
    """Delete ``user_id``'s subscription matching ``endpoint``; returns whether one was removed."""
    ep_hash = endpoint_hash(endpoint.strip())
    result = await db.execute(
        delete(PushSubscription).where(
            col(PushSubscription.user_id) == user_id,
            col(PushSubscription.endpoint_hash) == ep_hash,
        )
    )
    removed = int(result.rowcount or 0) > 0  # type: ignore[attr-defined]
    if removed:
        mark_written(db)
        await db.flush()
    return removed


async def delete_by_id(db: Any, user_id: str, subscription_id: uuid.UUID) -> bool:
    """Delete ``user_id``'s subscription matching ``subscription_id``."""
    result = await db.execute(
        delete(PushSubscription).where(
            col(PushSubscription.user_id) == user_id,
            col(PushSubscription.id) == subscription_id,
        )
    )
    removed = int(result.rowcount or 0) > 0  # type: ignore[attr-defined]
    if removed:
        mark_written(db)
        await db.flush()
    return removed
