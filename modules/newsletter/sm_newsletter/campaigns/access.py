"""Who may reach a campaign: records' list narrowing, on every request (ruling C4).

A campaign is only as visible as its list. Records owns the rule
(``allowed_roles``, widened by a ``records.type.<key>`` grant), so every
campaign read, list, write, preview, card refresh and test send asks it
through ``sm_records.contracts.newsletter`` with the caller's
:class:`CallerRoles` - not only when the list is chosen, since a list can be
narrowed after the campaign was written. A campaign on a list the caller may
not read answers 404, like one that does not exist: no existence oracle.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from sm_records.contracts.newsletter import CallerRoles, can_read_list, subscription_lists
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_newsletter.core.constants import KEILA_LIST_KEY
from sm_newsletter.core.errors import KeilaNotConfigured, ListForbidden, NotFound, UnknownList
from sm_newsletter.keila.config import get_keila_config
from sm_newsletter.models import Campaign

_TYPE_PERM_PREFIX = "records.type."
_WILDCARD_PERMS = frozenset({"*", "records.*", "records.type.*"})

MAX_ID = 2**31 - 1
"""The largest id a row can have: the id column is a plain ``INTEGER``, signed
32-bit on Postgres (SQLite takes 64 bits, but Postgres is the bound). A larger
id in a URL would overflow the query parameter instead of matching nothing."""

MAX_BIG_ID = 2**63 - 1
"""The same bound for a :func:`~sm_newsletter.models._cols.big_pk` table
(``BIGINT`` on Postgres), such as the suppressions."""

Roles = Sequence[str] | CallerRoles | None
"""What records' ``can_read_list`` takes; ``None`` is no caller (a worker)."""


async def _keila_enabled(session: AsyncSession, tenant_id: str) -> bool:
    cfg = await get_keila_config(session, tenant_id)
    return cfg is not None and cfg.enabled


def caller_roles_from_permissions(
    roles: Collection[str], permissions: Collection[str]
) -> CallerRoles:
    """Build ``CallerRoles`` from resolved roles and permissions with wildcard parity."""
    role_list = list(roles)
    if "admin" in role_list or any(p in _WILDCARD_PERMS for p in permissions):
        return CallerRoles(role_list)
    granted = [
        p[len(_TYPE_PERM_PREFIX) :]
        for p in permissions
        if p.startswith(_TYPE_PERM_PREFIX) and len(p) > len(_TYPE_PERM_PREFIX)
    ]
    return CallerRoles(role_list, granted=granted)


async def can_read_campaign_list(
    session: AsyncSession, *, tenant_id: str, type_key: str, roles: Roles
) -> bool:
    """Whether ``roles`` may currently read ``type_key`` in ``tenant_id``."""
    if type_key == KEILA_LIST_KEY:
        return await _keila_enabled(session, tenant_id)
    return await can_read_list(session, tenant_id=tenant_id, type_key=type_key, roles=roles)


async def _can_read(
    session: AsyncSession, *, tenant_id: str, type_key: str, roles: Roles
) -> bool:
    return await can_read_campaign_list(
        session, tenant_id=tenant_id, type_key=type_key, roles=roles
    )


async def readable_lists(session: AsyncSession, *, tenant_id: str, roles: Roles) -> list[str]:
    """The tenant's newsletter lists this caller may read, sorted."""
    keys = await subscription_lists(session, tenant_id=tenant_id)
    out = [
        key
        for key in keys
        if await can_read_list(session, tenant_id=tenant_id, type_key=key, roles=roles)
    ]
    if await _keila_enabled(session, tenant_id) and KEILA_LIST_KEY not in out:
        out = sorted([KEILA_LIST_KEY, *out])
    return out


async def check_list(session: AsyncSession, *, tenant_id: str, type_key: str, roles: Roles) -> None:
    """Refuse a list a campaign is about to be put on: 422 ``unknown_list`` when
    the tenant has no such list, 403 ``list_forbidden`` when it is narrowed
    past this caller, or 409 ``keila_not_configured`` for an unconfigured Keila list."""
    if type_key == KEILA_LIST_KEY:
        if not await _keila_enabled(session, tenant_id):
            raise KeilaNotConfigured()
        return
    if type_key not in await subscription_lists(session, tenant_id=tenant_id):
        raise UnknownList()
    if not await can_read_list(session, tenant_id=tenant_id, type_key=type_key, roles=roles):
        raise ListForbidden()


async def require_campaign(
    session: AsyncSession, *, tenant_id: str, campaign_id: int, roles: Roles
) -> Campaign:
    """The tenant's campaign ``campaign_id``, read fresh; :class:`NotFound` when
    there is none *or* its list is unreadable to this caller."""
    if not 0 < campaign_id <= MAX_ID:
        raise NotFound()
    stmt = (
        select(Campaign)
        .where(col(Campaign.id) == campaign_id, col(Campaign.tenant_id) == tenant_id)
        .execution_options(populate_existing=True)
    )
    campaign = (await session.execute(stmt)).scalars().first()
    if campaign is None or not await _can_read(
        session, tenant_id=tenant_id, type_key=campaign.list_type_key, roles=roles
    ):
        raise NotFound()
    return campaign


async def require_list(
    session: AsyncSession, *, tenant_id: str, list_type_key: str, roles: Roles
) -> None:
    """:class:`NotFound` unless ``list_type_key`` is one of the tenant's lists
    this caller may read: a missing, unreadable or non-list key answers alike."""
    if list_type_key == KEILA_LIST_KEY:
        if not await _keila_enabled(session, tenant_id):
            raise NotFound()
        return
    # One list's check, not `readable_lists`' (a records lookup for every list of the tenant).
    if list_type_key not in await subscription_lists(session, tenant_id=tenant_id):
        raise NotFound()
    if not await can_read_list(session, tenant_id=tenant_id, type_key=list_type_key, roles=roles):
        raise NotFound()
