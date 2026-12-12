"""Fail-closed follower recipient pagination and visibility checks for Events notifications."""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

from simple_module_core.access.principals import PRINCIPALS_KEY
from simple_module_core.access.user_directory import chunked, parse_user_ids
from simple_module_db import principal_for
from simple_module_db.scoping.query_filter import engine_policy
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_events.core import constants
from sm_events.core.access.events import visible_events
from sm_events.core.tenancy import DEFAULT_TENANT
from sm_events.models import Event, EventFollow

__all__ = ["iter_eligible_follower_batches"]

logger = logging.getLogger(__name__)


def _is_single_tenant(db: AsyncSession, tenant_id: str) -> bool:
    """Return True only when single-tenant mode is positively established for ``default``."""
    if tenant_id != DEFAULT_TENANT:
        return False
    registry = db.info.get(PRINCIPALS_KEY)
    if registry is not None:
        return not bool(getattr(registry, "multi_tenant", True))
    policy = engine_policy(db.sync_session)
    if policy is not None:
        return not bool(getattr(policy, "tenant_strict", True))
    return False


async def _filter_active_users(db: AsyncSession, candidate_ids: Sequence[str]) -> list[str]:
    """Exclude inactive or disabled local users; keep external IDs without a local row."""
    parsed = parse_user_ids(candidate_ids)
    if not parsed:
        return list(candidate_ids)
    try:
        from users.models import User
    except ImportError:
        return list(candidate_ids)
    blocked: set[uuid.UUID] = set()
    try:
        for group in chunked(list(parsed)):
            async with db.begin_nested():
                stmt = select(col(User.id), col(User.is_active), col(User.disabled_at)).where(
                    col(User.id).in_(group)
                )
                for uid, is_active, disabled_at in (await db.execute(stmt)).all():
                    if not is_active or disabled_at is not None:
                        blocked.add(uid)
    except Exception as exc:
        logger.warning(
            "events.notifications: account eligibility check failed (%s)", type(exc).__name__
        )
        return []
    if not blocked:
        return list(candidate_ids)
    blocked_ids = {raw for uid in blocked for raw in parsed.get(uid, ())}
    return [uid for uid in candidate_ids if uid not in blocked_ids]


async def _member_subset(
    db: AsyncSession, tenant_id: str, candidate_ids: Sequence[str]
) -> set[str]:
    if not candidate_ids:
        return set()
    try:
        from tenants.core.constants import TenantStatus
        from tenants.models import Membership, Tenant
    except ImportError:
        return set()
    members: set[str] = set()
    try:
        for group in chunked(candidate_ids):
            async with db.begin_nested():
                stmt = (
                    select(col(Membership.user_id))
                    .join(Tenant, col(Tenant.id) == col(Membership.tenant_id))
                    .where(
                        col(Membership.tenant_id) == tenant_id,
                        col(Tenant.status) == TenantStatus.ACTIVE,
                        col(Membership.user_id).in_(group),
                    )
                )
                members.update((await db.execute(stmt)).scalars().all())
    except Exception as exc:
        logger.warning(
            "events.notifications: tenant membership lookup failed (%s)", type(exc).__name__
        )
        return set()
    return members


async def _can_see_event(
    db: AsyncSession, *, tenant_id: str, user_id: str, event_id: uuid.UUID
) -> bool:
    """Whether ``user_id`` currently holds ``events.view`` and can see ``event_id``."""
    try:
        async with db.begin_nested():
            principal = await principal_for(db, user_id, tenant_id)
    except Exception as exc:
        logger.warning("events.notifications: principal lookup failed (%s)", type(exc).__name__)
        return False
    if principal is None or not principal.has(constants.PERM_VIEW):
        return False
    try:
        async with db.begin_nested():
            stmt: Any = visible_events(principal, include_unpublished=False).where(
                col(Event.id) == event_id
            )
            return (await db.execute(stmt)).scalar_one_or_none() is not None
    except Exception as exc:
        logger.warning("events.notifications: visibility check failed (%s)", type(exc).__name__)
        return False


async def iter_eligible_follower_batches(
    db: AsyncSession,
    *,
    tenant_id: str,
    event_id: uuid.UUID,
    batch_size: int = 500,
) -> AsyncIterator[list[tuple[str, str]]]:
    """Yield bounded ``(user_id, locale)`` batches of eligible followers for ``event_id``."""
    single_tenant = _is_single_tenant(db, tenant_id)
    after: str | None = None
    while True:
        stmt = (
            select(col(EventFollow.user_id), func.max(col(EventFollow.locale)))
            .where(col(EventFollow.tenant_id) == tenant_id, col(EventFollow.event_id) == event_id)
            .group_by(col(EventFollow.user_id))
            .order_by(col(EventFollow.user_id).asc())
            .limit(batch_size)
        )
        if after is not None:
            stmt = stmt.where(col(EventFollow.user_id) > after)
        async with db.begin_nested():
            rows = [(uid, loc or "") for uid, loc in (await db.execute(stmt)).all() if uid]
        if not rows:
            break
        after = rows[-1][0]
        locale_by_user = dict(rows)
        active = await _filter_active_users(db, [uid for uid, _ in rows])
        if active and not single_tenant:
            members = await _member_subset(db, tenant_id, active)
            active = [uid for uid in active if uid in members]
        eligible: list[tuple[str, str]] = []
        for uid in active:
            if await _can_see_event(db, tenant_id=tenant_id, user_id=uid, event_id=event_id):
                eligible.append((uid, locale_by_user[uid]))
        if eligible:
            yield eligible
        if len(rows) < batch_size:
            break
