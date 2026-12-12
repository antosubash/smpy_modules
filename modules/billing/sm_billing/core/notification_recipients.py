"""Recipient resolution and account eligibility checks for billing notifications."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from simple_module_core.access.user_directory import chunked, parse_user_ids
from simple_module_db.scoping.tenancy import DEFAULT_TENANT_ID
from sqlalchemy import select
from sqlmodel import col
from tenants.models import Membership
from users.core.constants import ADMIN_ROLE_NAME
from users.models import Role, User, UserRole

from sm_billing.core import constants as c
from sm_billing.core import subjects
from sm_billing.subscriptions.lifecycle import is_multi_tenant

if TYPE_CHECKING:
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResolvedRecipients:
    """Eligible user IDs and the appropriate billing link for those recipients."""

    user_ids: list[str]
    link: str


async def _filter_eligible_owners(db: AsyncSession, candidate_ids: Sequence[str]) -> list[str]:
    """Exclude inactive or disabled local users; preserve external IDs without a local row."""
    parsed = parse_user_ids(candidate_ids)
    if not parsed:
        return list(candidate_ids)
    blocked: set[uuid.UUID] = set()
    for group in chunked(list(parsed)):
        async with db.begin_nested():
            stmt = select(col(User.id), col(User.is_active), col(User.disabled_at)).where(
                col(User.id).in_(group)
            )
            for uid, is_active, disabled_at in (await db.execute(stmt)).all():
                if not is_active or disabled_at is not None:
                    blocked.add(uid)
    if not blocked:
        return list(candidate_ids)
    blocked_ids = {raw for uid in blocked for raw in parsed.get(uid, ())}
    return [uid for uid in candidate_ids if uid not in blocked_ids]


async def resolve_recipients(db: AsyncSession, app: FastAPI, subject: str) -> ResolvedRecipients:
    """Resolve eligible user IDs and target link to notify for ``subject``.

    All database reads run inside savepoints so statement failures never abort
    the caller's billing transaction.
    """
    if subjects.kind(subject) == c.SUBJECT_MODE_USER:
        uid = subjects.user_uuid(subject)
        if uid is None:
            return ResolvedRecipients([], c.MENU_URL)
        async with db.begin_nested():
            user = await db.get(User, uid)
        if user is None or not user.is_active or user.disabled_at is not None:
            return ResolvedRecipients([], c.MENU_URL)
        return ResolvedRecipients([str(uid)], c.MENU_URL)

    async with db.begin_nested():
        owner_rows = (
            (
                await db.execute(
                    select(col(Membership.user_id)).where(
                        col(Membership.tenant_id) == subject,
                        col(Membership.role) == c.TENANT_ROLE_OWNER,
                    )
                )
            )
            .scalars()
            .all()
        )
    candidates = [str(uid) for uid in owner_rows if uid]
    if candidates:
        eligible = await _filter_eligible_owners(db, candidates)
        if eligible:
            return ResolvedRecipients(eligible, c.MENU_URL)

    # Single-tenant hosts often have no ``tenants_membership`` rows for ``"default"``;
    # fall back to active, enabled Admin-role holders (matching ``users.core.administrators``)
    # and link them to the admin billing screen rather than the tenant-scoped page.
    # Never fall back in multi-tenant mode.
    if subject != DEFAULT_TENANT_ID or is_multi_tenant(app):
        return ResolvedRecipients([], c.MENU_URL)

    admin_role_users = (
        select(col(UserRole.user_id))
        .join(Role, col(Role.id) == col(UserRole.role_id))
        .where(col(Role.name) == ADMIN_ROLE_NAME)
    )
    async with db.begin_nested():
        admin_rows = (
            (
                await db.execute(
                    select(col(User.id)).where(
                        col(User.is_active).is_(True),
                        col(User.disabled_at).is_(None),
                        col(User.id).in_(admin_role_users),
                    )
                )
            )
            .scalars()
            .all()
        )
    return ResolvedRecipients([str(uid) for uid in admin_rows], c.ADMIN_MENU_URL)
