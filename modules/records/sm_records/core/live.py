"""Optional realtime invalidation for record types (reindex and import)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from functools import partial
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from simple_module_core.access.resources import ACTION_VIEW, ResourcePrincipal
from simple_module_db.engine.callbacks import register_on_commit
from sqlalchemy import false
from sqlalchemy.ext.asyncio import AsyncSession

from sm_records.core import constants
from sm_records.core.tenancy import TenantRequired, bound_tenant, resolve_admin, tenant_scope
from sm_records.models import RecordType
from sm_records.records.services import types as type_service
from sm_records.records.services._access import caller_access, request_role_map, role_blocked
from sm_records.records.services.errors import NotFound

_TYPE_KEY_RE = re.compile(constants.TYPE_KEY_PATTERN)


class RecordTypePolicy:
    """``ResourcePolicy`` for :class:`RecordType` realtime subscriptions.

    Mirrors :func:`sm_records.web.deps.load_schema_type`,
    :func:`sm_records.web.endpoints.views_types`, and
    :func:`sm_records.web.deps.check_type_roles`:

    * Every subscriber must be authenticated and hold ``records.view``.
    * For schema/reindex updates (``allow_type_managers=True``), callers holding
      ``records.manage_types`` are admitted to any type in the bound tenant so a
      type manager watching ``ReindexStatus`` is never locked out by
      ``allowed_roles``.
    * For record-list/import updates (``allow_type_managers=False``),
      ``allowed_roles`` narrowing applies to everyone (with non-wildcard
      ``records.type.<key>`` grants honoured).
    """

    def __init__(self, *, allow_type_managers: bool = True) -> None:
        self._allow_type_managers = allow_type_managers

    def filter(self, principal: ResourcePrincipal, action: str, stmt: Any) -> Any:
        if action != ACTION_VIEW or principal.user_id is None:
            return stmt.where(false())
        if principal.has(constants.PERM_VIEW):
            return stmt
        return stmt.where(false())

    def can(
        self,
        principal: ResourcePrincipal,
        action: str,
        obj: Any,
        *,
        role_map: Mapping[str, Any] | None = None,
    ) -> bool:
        if action != ACTION_VIEW or principal.user_id is None:
            return False
        if not principal.has(constants.PERM_VIEW):
            return False
        if self._allow_type_managers and principal.has(constants.PERM_MANAGE_TYPES):
            return True
        roles = caller_access(principal, principal.permissions, role_map=role_map)
        return not role_blocked(obj, roles)


RECORD_TYPE_POLICY = RecordTypePolicy(allow_type_managers=True)
RECORD_LIST_POLICY = RecordTypePolicy(allow_type_managers=False)


async def _load_authorized_type(
    request: Request,
    principal: ResourcePrincipal,
    key: str | None,
    policy: RecordTypePolicy,
) -> bool:
    if (
        key is None
        or len(key) > constants.MAX_KEY_LEN
        or _TYPE_KEY_RE.fullmatch(key) is None
        or principal.user_id is None
        or not principal.has(constants.PERM_VIEW)
    ):
        return False
    try:
        tenant = resolve_admin(request)
    except (HTTPException, TenantRequired):
        return False
    sm = getattr(request.app.state, "sm", None)
    db_state = getattr(sm, "db", None)
    if db_state is None:
        return False
    with tenant_scope(tenant):
        async with db_state.session_factory() as db:
            try:
                rtype: RecordType = await type_service.get_type(db, key)
            except NotFound:
                return False
    return policy.can(
        principal,
        ACTION_VIEW,
        rtype,
        role_map=request_role_map(request),
    )


async def authorize_type(
    request: Request,
    principal: ResourcePrincipal,
    key: str | None,
) -> bool:
    """Authorize a browser SSE subscription to ``records.type:<key>``."""
    return await _load_authorized_type(request, principal, key, RECORD_TYPE_POLICY)


async def authorize_records(
    request: Request,
    principal: ResourcePrincipal,
    key: str | None,
) -> bool:
    """Authorize a browser SSE subscription to ``records.records:<key>``."""
    return await _load_authorized_type(request, principal, key, RECORD_LIST_POLICY)


def register_realtime_channel(app: FastAPI) -> bool:
    """Register records channels when ``simple_module_realtime`` is installed and mounted."""
    try:
        from sm_realtime.contracts import ChannelSpec, register_channel
    except ImportError:
        return False
    if getattr(app.state, "sm_realtime", None) is None:
        return False
    specs = (
        ChannelSpec(name=constants.REALTIME_CHANNEL, authorize=authorize_type),
        ChannelSpec(name=constants.REALTIME_RECORDS_CHANNEL, authorize=authorize_records),
    )
    for spec in specs:
        try:
            register_channel(app, spec)
        except ValueError:
            # Idempotent across in-process lifespan restarts.
            continue
    return True


async def broadcast_type_invalidation(
    type_key: str,
    *,
    channel: str = constants.REALTIME_CHANNEL,
    event: str,
    only: tuple[str, ...],
    tenant_id: str | None = None,
    to_others: bool = False,
) -> bool:
    """Best-effort async realtime invalidation via the web hub (reaches Redis + local)."""
    try:
        from sm_realtime.contracts import broadcast
    except ImportError:
        return False
    await broadcast(
        channel,
        key=type_key,
        event=event,
        only=only,
        to_others=to_others,
        tenant_id=tenant_id,
    )
    return True


def broadcast_type_invalidation_sync(
    type_key: str,
    *,
    channel: str = constants.REALTIME_CHANNEL,
    event: str,
    only: tuple[str, ...],
    tenant_id: str | None = None,
    to_others: bool = False,
) -> bool:
    """Best-effort sync realtime invalidation for standalone workers/CLI."""
    try:
        from sm_realtime.contracts import broadcast_sync
    except ImportError:
        return False
    return broadcast_sync(
        channel,
        key=type_key,
        event=event,
        only=only,
        to_others=to_others,
        tenant_id=tenant_id,
    )


async def notify_reindexed(type_key: str, tenant_id: str, *, sync: bool = False) -> bool:
    """Broadcast a reindex invalidation (async via web hub, or sync for CLI)."""
    if sync:
        return broadcast_type_invalidation_sync(
            type_key,
            event=constants.REALTIME_EVENT_REINDEXED,
            only=constants.REALTIME_REINDEX_ONLY,
            tenant_id=tenant_id,
            to_others=False,
        )
    return await broadcast_type_invalidation(
        type_key,
        event=constants.REALTIME_EVENT_REINDEXED,
        only=constants.REALTIME_REINDEX_ONLY,
        tenant_id=tenant_id,
        to_others=False,
    )


async def _emit_import_invalidation(type_key: str, tenant: str) -> None:
    await broadcast_type_invalidation(
        type_key,
        channel=constants.REALTIME_RECORDS_CHANNEL,
        event=constants.REALTIME_EVENT_IMPORTED,
        only=constants.REALTIME_IMPORT_ONLY,
        tenant_id=tenant,
        to_others=True,
    )


def notify_import_after_commit(
    db: AsyncSession,
    type_key: str,
    *,
    tenant_id: str | None = None,
) -> None:
    """Broadcast an import invalidation once ``db`` commits (nothing on rollback)."""
    tenant = tenant_id if tenant_id is not None else bound_tenant()
    register_on_commit(db, partial(_emit_import_invalidation, type_key, tenant))
