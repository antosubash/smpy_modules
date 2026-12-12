"""Recipient resolution and permission checks for workflow notifications.

Kept separate from :mod:`sm_workflows.core.notifications` so recipient pagination,
multi-tenant membership checks, and permission lookups stay bounded and readable.
All failures fail closed (empty recipients or no admin link) and never break
workflow execution.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Final

from simple_module_core.access.principals import PRINCIPALS_KEY
from simple_module_core.access.tenancy import TENANT_ROLE_PREFIX, is_tenant_role
from simple_module_core.access.user_directory import chunked, parse_user_ids
from simple_module_db import principal_for
from simple_module_db.scoping._engine_policies import session_policy
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.core import constants
from sm_workflows.core.tenancy import DEFAULT_TENANT

__all__ = [
    "can_view_run",
    "iter_approval_recipient_batches",
]

logger = logging.getLogger(__name__)

_MEMBERSHIP_CHUNK: Final = 250
_WILDCARD_PERMISSION: Final = "*"


def _is_single_tenant(db: AsyncSession, tenant_id: str) -> bool:
    """Return True only when single-tenant mode is positively established for ``default``."""
    if tenant_id != DEFAULT_TENANT:
        return False
    registry = db.info.get(PRINCIPALS_KEY)
    if registry is not None:
        return not bool(getattr(registry, "multi_tenant", True))
    policy = session_policy(db.sync_session)
    if policy is not None:
        return not bool(getattr(policy, "tenant_strict", True))
    try:
        from background_tasks.core import sync_db

        eng_policy = sync_db.engine_tenancy()
        return not bool(getattr(eng_policy, "tenant_strict", True))
    except Exception:
        return False


async def can_view_run(db: AsyncSession | None, tenant_id: str, user_id: str) -> bool:
    """Whether ``user_id`` currently holds ``workflows.view`` in ``tenant_id`` (fail closed)."""
    if db is None:
        return False
    try:
        principal = await principal_for(db, user_id, tenant_id)
    except Exception as exc:
        logger.debug(
            "workflows: could not check workflows.view for initiator (%s)", type(exc).__name__
        )
        return False
    if principal is None:
        return False
    perms = principal.permissions
    return constants.PERM_VIEW in perms or _WILDCARD_PERMISSION in perms


async def _member_subset(
    db: AsyncSession, tenant_id: str, candidate_ids: Sequence[str]
) -> set[str]:
    """Return the subset of ``candidate_ids`` that belong to ``tenant_id``."""
    if not candidate_ids:
        return set()
    try:
        from tenants.models import Membership
    except ImportError:
        return set()
    members: set[str] = set()
    try:
        for group in chunked(candidate_ids, _MEMBERSHIP_CHUNK):
            async with db.begin_nested():
                stmt = select(col(Membership.user_id)).where(
                    col(Membership.tenant_id) == tenant_id,
                    col(Membership.user_id).in_(group),
                )
                members.update((await db.execute(stmt)).scalars().all())
    except Exception as exc:
        logger.warning(
            "workflows: could not resolve tenant membership subset (%s)", type(exc).__name__
        )
        return set()
    return members


async def _user_has_role(db: AsyncSession, tenant_id: str, user_id: str, role: str) -> bool:
    """Verify that ``user_id`` currently holds ``role`` in ``tenant_id``."""
    if is_tenant_role(role):
        try:
            from tenants.models import Membership
        except ImportError:
            return False
        tenant_role = role.removeprefix(TENANT_ROLE_PREFIX)
        try:
            async with db.begin_nested():
                stmt = (
                    select(col(Membership.user_id))
                    .where(
                        col(Membership.tenant_id) == tenant_id,
                        col(Membership.user_id) == user_id,
                        col(Membership.role) == tenant_role,
                    )
                    .limit(1)
                )
                return (await db.execute(stmt)).scalar_one_or_none() is not None
        except Exception as exc:
            logger.warning(
                "workflows: could not verify tenant role for user (%s)", type(exc).__name__
            )
            return False

    parsed = parse_user_ids([user_id])
    if not parsed:
        return False
    uid = next(iter(parsed))
    try:
        from users.models import Role, User, UserRole
    except ImportError:
        return False
    try:
        async with db.begin_nested():
            stmt = (
                select(col(User.id))
                .join(UserRole, col(UserRole.user_id) == col(User.id))
                .join(Role, col(Role.id) == col(UserRole.role_id))
                .where(
                    col(User.id) == uid,
                    col(Role.name) == role,
                    col(User.is_active).is_(True),
                    col(User.disabled_at).is_(None),
                )
                .limit(1)
            )
            found = (await db.execute(stmt)).scalar_one_or_none()
    except Exception as exc:
        logger.warning(
            "workflows: could not verify platform role for user (%s)", type(exc).__name__
        )
        return False
    if found is None:
        return False
    if _is_single_tenant(db, tenant_id):
        return True
    canonical = str(uid)
    return canonical in await _member_subset(db, tenant_id, [canonical])


async def _iter_tenant_role_batches(
    db: AsyncSession, tenant_id: str, tenant_role: str, batch_size: int
) -> AsyncIterator[list[str]]:
    try:
        from tenants.models import Membership
    except ImportError:
        return
    after_id: str | None = None
    while True:
        try:
            async with db.begin_nested():
                stmt = (
                    select(col(Membership.user_id))
                    .where(
                        col(Membership.tenant_id) == tenant_id,
                        col(Membership.role) == tenant_role,
                    )
                    .order_by(col(Membership.user_id))
                    .limit(batch_size)
                )
                if after_id is not None:
                    stmt = stmt.where(col(Membership.user_id) > after_id)
                rows = list((await db.execute(stmt)).scalars().all())
        except Exception as exc:
            logger.warning(
                "workflows: could not resolve tenant role recipients (%s)", type(exc).__name__
            )
            return
        if not rows:
            return
        yield rows
        if len(rows) < batch_size:
            return
        after_id = rows[-1]


async def _iter_platform_role_batches(
    db: AsyncSession, tenant_id: str, role: str, batch_size: int
) -> AsyncIterator[list[str]]:
    try:
        from users.models import Role, User, UserRole
    except ImportError:
        return
    single_tenant = _is_single_tenant(db, tenant_id)
    after_uid: uuid.UUID | None = None
    buf: list[str] = []
    while True:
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
                    .limit(batch_size)
                )
                if after_uid is not None:
                    stmt = stmt.where(col(User.id) > after_uid)
                rows = list((await db.execute(stmt)).scalars().all())
        except Exception as exc:
            logger.warning("workflows: could not resolve role recipients (%s)", type(exc).__name__)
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
        yield [user_id]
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
