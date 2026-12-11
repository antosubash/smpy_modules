"""Optional realtime invalidation for record types (reindex and import)."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from functools import partial
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from simple_module_core.access.resources import ACTION_VIEW, ResourcePrincipal
from simple_module_db.engine.callbacks import register_on_commit
from sqlalchemy import false, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_records.core import constants
from sm_records.core.tenancy import TenantRequired, bound_tenant, resolve_admin, tenant_scope
from sm_records.models import RecordType
from sm_records.records.services._access import (
    CallerRoles,
    _wildcard_by_role,
    request_role_map,
    role_blocked,
    type_grants,
)

logger = logging.getLogger(__name__)
_TYPE_KEY_RE = re.compile(constants.TYPE_KEY_PATTERN)


def _caller_roles_for_principal(
    principal: ResourcePrincipal,
    role_map: Mapping[str, Any] | None = None,
) -> CallerRoles:
    """Build :class:`CallerRoles` from a realtime :class:`ResourcePrincipal`."""
    roles = list(principal.roles)
    if _wildcard_by_role(roles, role_map):
        return CallerRoles(roles)
    return CallerRoles(roles, type_grants(principal.permissions))


class RecordTypePolicy:
    """``ResourcePolicy`` for :class:`RecordType` realtime subscriptions.

    Mirrors :func:`sm_records.web.deps.load_schema_type` and
    :func:`sm_records.web.deps.check_type_roles`:

    * ``records.manage_types`` admits any type in the bound tenant (so a type
      manager watching ``ReindexStatus`` is never locked out by ``allowed_roles``).
    * ``records.view`` admits a type unless ``allowed_roles`` narrows the caller
      out (with non-wildcard ``records.type.<key>`` grants honoured).
    """

    def filter(self, principal: ResourcePrincipal, action: str, stmt: Any) -> Any:
        if action != ACTION_VIEW or principal.user_id is None:
            return stmt.where(false())
        if principal.has(constants.PERM_MANAGE_TYPES) or principal.has(constants.PERM_VIEW):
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
        if principal.has(constants.PERM_MANAGE_TYPES):
            return True
        if not principal.has(constants.PERM_VIEW):
            return False
        roles = _caller_roles_for_principal(principal, role_map=role_map)
        return not role_blocked(obj, roles)


RECORD_TYPE_POLICY = RecordTypePolicy()


async def authorize_type(
    request: Request,
    principal: ResourcePrincipal,
    key: str | None,
) -> bool:
    """Authorize a browser SSE subscription to ``records.type:<key>``."""
    if key is None or _TYPE_KEY_RE.fullmatch(key) is None:
        return False
    if principal.user_id is None:
        return False
    if not (principal.has(constants.PERM_MANAGE_TYPES) or principal.has(constants.PERM_VIEW)):
        return False
    try:
        tenant = resolve_admin(request)
    except (HTTPException, TenantRequired):
        return False
    sm = getattr(request.app.state, "sm", None)
    db_state = getattr(sm, "db", None)
    if db_state is None:
        return False
    stmt = RECORD_TYPE_POLICY.filter(
        principal,
        ACTION_VIEW,
        select(RecordType).where(col(RecordType.key) == key),
    )
    with tenant_scope(tenant):
        async with db_state.session_factory() as db:
            rtype = (await db.execute(stmt)).scalar_one_or_none()
    if rtype is None:
        return False
    return RECORD_TYPE_POLICY.can(
        principal,
        ACTION_VIEW,
        rtype,
        role_map=request_role_map(request),
    )


def register_realtime_channel(app: FastAPI) -> bool:
    """Register ``records.type`` when ``simple_module_realtime`` is installed and mounted."""
    try:
        from sm_realtime.contracts import ChannelSpec, register_channel
    except ImportError:
        return False
    if getattr(app.state, "sm_realtime", None) is None:
        return False
    try:
        register_channel(
            app,
            ChannelSpec(
                name=constants.REALTIME_CHANNEL,
                authorize=authorize_type,
            ),
        )
    except ValueError:
        # Idempotent across in-process lifespan restarts.
        return True
    return True


def broadcast_type_invalidation(
    type_key: str,
    *,
    event: str,
    only: tuple[str, ...],
    tenant_id: str | None = None,
    to_others: bool = False,
) -> bool:
    """Best-effort realtime invalidation for one record type; no-op without realtime."""
    try:
        from sm_realtime.contracts import broadcast_sync
    except ImportError:
        return False
    return broadcast_sync(
        constants.REALTIME_CHANNEL,
        key=type_key,
        event=event,
        only=only,
        to_others=to_others,
        tenant_id=tenant_id,
    )


def _emit_import_invalidation(type_key: str, tenant: str) -> None:
    broadcast_type_invalidation(
        type_key,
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
