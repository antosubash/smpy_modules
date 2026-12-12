"""Recipient resolution and permission checks for workflow notifications.

All failures fail closed and never break workflow execution.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

from simple_module_core.access.principals import PRINCIPALS_KEY
from simple_module_core.access.tenancy import TENANT_ROLE_PREFIX, is_tenant_role
from simple_module_core.access.user_directory import chunked, parse_user_ids
from simple_module_db import principal_for
from simple_module_db.scoping.query_filter import engine_policy
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.core import constants
from sm_workflows.core.tenancy import DEFAULT_TENANT

__all__ = ["can_view_run", "iter_approval_recipient_batches"]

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
    try:
        from background_tasks.core import sync_db

        if sync_db.worker_tenancy() is None:
            return False
        return not bool(getattr(sync_db.engine_tenancy(), "tenant_strict", True))
    except Exception:
        return False


async def can_view_run(db: AsyncSession | None, tenant_id: str, user_id: str) -> bool:
    """Whether ``user_id`` currently holds ``workflows.view`` in ``tenant_id`` (fail closed)."""
    if db is None:
        return False
    try:
        principal = await principal_for(db, user_id, tenant_id)
    except Exception as exc:
        logger.debug("workflows: workflows.view check failed (%s)", type(exc).__name__)
        return False
    return principal is not None and principal.has(constants.PERM_VIEW)


def _active_membership_stmt(tenant_id: str) -> Any:
    from tenants.core.constants import TenantStatus
    from tenants.models import Membership, Tenant

    return (
        select(col(Membership.user_id))
        .join(Tenant, col(Tenant.id) == col(Membership.tenant_id))
        .where(
            col(Membership.tenant_id) == tenant_id,
            col(Tenant.status) == TenantStatus.ACTIVE,
        )
    )


async def _member_subset(
    db: AsyncSession, tenant_id: str, candidate_ids: Sequence[str]
) -> set[str]:
    if not candidate_ids:
        return set()
    try:
        from tenants.models import Membership
    except ImportError:
        return set()
    members: set[str] = set()
    try:
        for group in chunked(candidate_ids):
            async with db.begin_nested():
                stmt = _active_membership_stmt(tenant_id).where(col(Membership.user_id).in_(group))
                members.update((await db.execute(stmt)).scalars().all())
    except Exception as exc:
        logger.warning("workflows: tenant membership lookup failed (%s)", type(exc).__name__)
        return set()
    return members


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
        logger.warning("workflows: account eligibility check failed (%s)", type(exc).__name__)
        return []
    if not blocked:
        return list(candidate_ids)
    blocked_raw = {raw for uid in blocked for raw in parsed.get(uid, ())}
    return [uid for uid in candidate_ids if uid not in blocked_raw]


def _platform_role_stmt(role: str) -> Any:
    from users.models import Role, User, UserRole

    return (
        select(col(User.id))
        .join(UserRole, col(UserRole.user_id) == col(User.id))
        .join(Role, col(Role.id) == col(UserRole.role_id))
        .where(
            col(Role.name) == role, col(User.is_active).is_(True), col(User.disabled_at).is_(None)
        )
    )


async def _user_has_role(db: AsyncSession, tenant_id: str, user_id: str, role: str) -> bool:
    if is_tenant_role(role):
        try:
            from tenants.models import Membership
        except ImportError:
            return False
        trole = role.removeprefix(TENANT_ROLE_PREFIX)
        try:
            async with db.begin_nested():
                stmt = (
                    _active_membership_stmt(tenant_id)
                    .where(col(Membership.user_id) == user_id, col(Membership.role) == trole)
                    .limit(1)
                )
                found = (await db.execute(stmt)).scalar_one_or_none()
        except Exception as exc:
            logger.warning("workflows: tenant role check failed (%s)", type(exc).__name__)
            return False
        return found is not None and bool(await _filter_active_users(db, [user_id]))

    parsed = parse_user_ids([user_id])
    if not parsed:
        return False
    uid = next(iter(parsed))
    if str(uid) != user_id:
        return False
    try:
        from users.models import User
    except ImportError:
        return False
    try:
        async with db.begin_nested():
            found = (
                await db.execute(_platform_role_stmt(role).where(col(User.id) == uid).limit(1))
            ).scalar_one_or_none()
    except Exception as exc:
        logger.warning("workflows: platform role check failed (%s)", type(exc).__name__)
        return False
    if found is None:
        return False
    return _is_single_tenant(db, tenant_id) or str(uid) in await _member_subset(
        db, tenant_id, [str(uid)]
    )


async def _iter_tenant_role_batches(
    db: AsyncSession, tenant_id: str, trole: str, batch_size: int
) -> AsyncIterator[list[str]]:
    try:
        from tenants.models import Membership
    except ImportError:
        return
    after_id: str | None = None
    buf: list[str] = []
    while True:
        try:
            async with db.begin_nested():
                stmt = (
                    _active_membership_stmt(tenant_id)
                    .where(col(Membership.role) == trole)
                    .order_by(col(Membership.user_id))
                    .limit(batch_size)
                )
                if after_id is not None:
                    stmt = stmt.where(col(Membership.user_id) > after_id)
                rows = list((await db.execute(stmt)).scalars().all())
        except Exception as exc:
            logger.warning("workflows: tenant role lookup failed (%s)", type(exc).__name__)
            return
        if not rows:
            break
        buf.extend(await _filter_active_users(db, rows))
        while len(buf) >= batch_size:
            yield buf[:batch_size]
            del buf[:batch_size]
        if len(rows) < batch_size:
            break
        after_id = rows[-1]
    if buf:
        yield buf


async def _iter_platform_role_batches(
    db: AsyncSession, tenant_id: str, role: str, batch_size: int
) -> AsyncIterator[list[str]]:
    try:
        from users.models import User
    except ImportError:
        return
    single_tenant = _is_single_tenant(db, tenant_id)
    after_uid: uuid.UUID | None = None
    buf: list[str] = []
    while True:
        try:
            async with db.begin_nested():
                stmt = _platform_role_stmt(role).order_by(col(User.id)).limit(batch_size)
                if after_uid is not None:
                    stmt = stmt.where(col(User.id) > after_uid)
                rows = list((await db.execute(stmt)).scalars().all())
        except Exception as exc:
            logger.warning("workflows: platform role lookup failed (%s)", type(exc).__name__)
            return
        if not rows:
            break
        page_ids = [str(uid) for uid in rows]
        if single_tenant:
            buf.extend(page_ids)
        else:
            members = await _member_subset(db, tenant_id, page_ids)
            buf.extend(uid for uid in page_ids if uid in members)
        while len(buf) >= batch_size:
            yield buf[:batch_size]
            del buf[:batch_size]
        if len(rows) < batch_size:
            break
        after_uid = rows[-1]
    if buf:
        yield buf


async def iter_approval_recipient_batches(
    db: AsyncSession,
    tenant_id: str,
    *,
    user_id: str | None,
    role: str | None,
    batch_size: int,
) -> AsyncIterator[list[str]]:
    """Yield bounded batches of eligible recipient IDs for a bound approval wait."""
    if user_id is not None and role is not None:
        if await _user_has_role(db, tenant_id, user_id, role):
            yield [user_id]
        return
    if user_id is not None:
        if not _is_single_tenant(db, tenant_id) and user_id not in await _member_subset(
            db, tenant_id, [user_id]
        ):
            return
        if eligible := await _filter_active_users(db, [user_id]):
            yield eligible
        return
    if role is None:
        return
    if is_tenant_role(role):
        async for batch in _iter_tenant_role_batches(
            db, tenant_id, role.removeprefix(TENANT_ROLE_PREFIX), batch_size
        ):
            yield batch
        return
    async for batch in _iter_platform_role_batches(db, tenant_id, role, batch_size):
        yield batch
