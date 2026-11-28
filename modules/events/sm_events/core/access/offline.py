"""Live feed/reminder accounts resolved through the framework's session-owned principal.

The directory supplies recipient details; ``principal_for`` reads current platform and tenant
roles, role overlays and direct grants. The extra membership guard preserves the feed's
fail-closed handling of mounted apps and tenants outside a single-tenant host.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from simple_module_core.access.resources import ResourcePrincipal
from simple_module_core.access.tenancy import tenant_member_ids
from simple_module_core.access.user_directory import DirectoryUser, get_user_directory
from simple_module_core.modules.app_state import get_services
from simple_module_db import principal_for

from sm_events.calendar.plugins.extension_types import SourceViewer
from sm_events.core.tenancy import DEFAULT_TENANT, TenancyMode, mode_of, request_mode

__all__ = ["OfflineAccount", "feed_viewer", "offline_accounts", "offline_principal"]


def _everyone_is_in(app: Any, tenant_id: str, request: Request | None) -> bool:
    """Whether the tenant is the one tenant of a single-tenant host, decided as the request
    paths do (``unscoped_single``): the mode is per request (a mounted app the framework has no
    answer for may be single in name only), and a tenant something upstream resolved that is
    not the default means the shortcut is off, so a wrong ``single`` fails closed.

    With no request (a worker) there is nothing per-request to ask: only the app's stored
    SINGLE mode with the default tenant may skip the lookup."""
    if tenant_id != DEFAULT_TENANT:
        return False
    stored = mode_of(app)
    if request is None:
        return stored is TenancyMode.SINGLE
    if request_mode(request, stored) is not TenancyMode.SINGLE:
        return False
    return getattr(request.state, "tenant_id", None) in (None, DEFAULT_TENANT)


async def _members(
    app: Any, db: Any, user_ids: list[str], tenant_id: str, request: Request | None
) -> set[str]:
    """Which of ``user_ids`` are in the tenant: all of them on a single-tenant host, else the
    membership store's answer, and nobody when there is no store (fail closed)."""
    if _everyone_is_in(app, tenant_id, request):
        return set(user_ids)
    members = await tenant_member_ids(app, db, tenant_id, user_ids)
    return set() if members is None else members & set(user_ids)


@dataclass(frozen=True)
class OfflineAccount:
    """An account as the offline principal sees it: the directory's record (address, name,
    ``email_verified``) and the principal that account holds in the tenant right now."""

    user: DirectoryUser
    principal: ResourcePrincipal
    roles: tuple[str, ...]


async def offline_accounts(
    app: Any, db: Any, *, user_ids: Collection[str], tenant_id: str, request: Request | None
) -> dict[str, OfflineAccount]:
    """Load recipient details in a batch and resolve each account's current principal.

    Missing, inactive and non-member accounts are omitted. Provider failures propagate;
    callers must fail closed.
    """
    ids = sorted(set(user_ids))
    if not ids:
        return {}
    registry = getattr(get_services(app), "permissions", None)
    if registry is None:
        return {}
    found = await get_user_directory(app).get_many(db, ids, with_roles=True)
    live = {i: u for i, u in found.items() if u.is_active}
    if not live:
        return {}
    accounts: dict[str, OfflineAccount] = {}
    for user_id in sorted(await _members(app, db, sorted(live), tenant_id, request)):
        record = live[user_id]
        if record.roles is None:
            continue
        principal = await principal_for(db, user_id, tenant_id)
        if principal is not None:
            accounts[user_id] = OfflineAccount(
                user=record, principal=principal, roles=tuple(sorted(principal.roles))
            )
    return accounts


async def offline_principal(
    app: Any, db: Any, *, user_id: str, tenant_id: str, request: Request | None
) -> ResourcePrincipal | None:
    """The current account principal, including tenant roles, or ``None`` if unusable."""
    got = await offline_accounts(app, db, user_ids=[user_id], tenant_id=tenant_id, request=request)
    return got[user_id].principal if user_id in got else None


async def feed_viewer(
    app: Any, db: Any, *, user_id: str, tenant_id: str, request: Request | None
) -> SourceViewer | None:
    """The same person as :func:`offline_principal`, as a plugin source sees a viewer: roles from
    the live principal (a source may narrow by role), the permissions the principal holds, and the
    role map. ``None`` under every doubt, and the feed then calls no plugin source for them."""
    got = await offline_accounts(app, db, user_ids=[user_id], tenant_id=tenant_id, request=request)
    account = got.get(user_id)
    if account is None:
        return None
    registry = get_services(app).permissions
    role_map = getattr(registry, "role_map", None)
    return SourceViewer(
        user_id=user_id,
        roles=account.roles,
        permissions=account.principal.permissions,
        role_map=dict(role_map) if role_map is not None else None,
    )
