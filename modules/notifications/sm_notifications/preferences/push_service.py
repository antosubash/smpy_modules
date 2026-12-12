"""CRUD operations for a user's Web Push subscriptions (tenant- and user-scoped)."""

from __future__ import annotations

import uuid
from hashlib import sha256
from typing import Any

from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import mark_written
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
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


def _serialize(row: PushSubscription) -> dict[str, Any]:
    """Serialize one subscription without exposing key material."""
    return {
        "id": str(row.id),
        "endpoint": row.endpoint,
        "user_agent": row.user_agent,
        "created_at": row.created_at.isoformat(),
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
    }


async def _lock_user(db: Any, user_id: str) -> None:
    """Serialize one user's push subscription writes on Postgres."""
    if db.get_bind().dialect.name != "postgresql":
        return
    digest = sha256(f"notifications.push_subs:{bound_tenant()}:{user_id}".encode()).digest()
    key = int.from_bytes(digest[:8], "big", signed=True)
    await db.execute(select(func.pg_advisory_xact_lock(key)))


async def _find_by_hash(db: Any, user_id: str, ep_hash: str) -> PushSubscription | None:
    return (
        await db.execute(
            select(PushSubscription).where(
                col(PushSubscription.user_id) == user_id,
                col(PushSubscription.endpoint_hash) == ep_hash,
            )
        )
    ).scalar_one_or_none()


async def list_for_user(db: Any, user_id: str) -> list[dict[str, Any]]:
    """Return ``user_id``'s subscriptions in the bound tenant (never exposing key material)."""
    rows = (
        await db.execute(
            select(PushSubscription)
            .where(col(PushSubscription.user_id) == user_id)
            .order_by(col(PushSubscription.created_at).desc(), col(PushSubscription.id).desc())
        )
    ).scalars().all()
    return [_serialize(row) for row in rows]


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

    await _lock_user(db, user_id)
    existing = await _find_by_hash(db, user_id, ep_hash)
    if existing is not None:
        return await _update_existing(db, existing, clean_endpoint, p256dh, auth, ua, now)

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
    try:
        async with db.begin_nested():
            db.add(sub)
            await db.flush()
    except IntegrityError:
        existing = await _find_by_hash(db, user_id, ep_hash)
        if existing is None:
            raise
        return await _update_existing(db, existing, clean_endpoint, p256dh, auth, ua, now)
    return _serialize(sub)


async def _update_existing(
    db: Any,
    existing: PushSubscription,
    clean_endpoint: str,
    p256dh: str,
    auth: str,
    ua: str | None,
    now: Any,
) -> dict[str, Any]:
    existing.endpoint = clean_endpoint
    existing.p256dh = p256dh.strip()
    existing.auth = auth.strip()
    if ua is not None:
        existing.user_agent = ua
    existing.last_used_at = now
    await db.flush()
    return _serialize(existing)


async def _delete_where(db: Any, *criteria: Any) -> bool:
    result = await db.execute(delete(PushSubscription).where(*criteria))
    removed = int(result.rowcount or 0) > 0  # type: ignore[attr-defined]
    if removed:
        mark_written(db)
        await db.flush()
    return removed


async def delete_by_endpoint(db: Any, user_id: str, endpoint: str) -> bool:
    """Delete ``user_id``'s subscription matching ``endpoint``; returns whether one was removed."""
    return await _delete_where(
        db,
        col(PushSubscription.user_id) == user_id,
        col(PushSubscription.endpoint_hash) == endpoint_hash(endpoint.strip()),
    )


async def delete_by_id(db: Any, user_id: str, subscription_id: uuid.UUID) -> bool:
    """Delete ``user_id``'s subscription matching ``subscription_id``."""
    return await _delete_where(
        db,
        col(PushSubscription.user_id) == user_id,
        col(PushSubscription.id) == subscription_id,
    )
