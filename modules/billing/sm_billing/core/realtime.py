"""Optional realtime invalidation for billing subscriptions and usage."""

from __future__ import annotations

from functools import partial
from typing import Any

from fastapi import FastAPI, Request
from simple_module_core.access.resources import ACTION_VIEW, ResourcePrincipal
from simple_module_db.engine.callbacks import register_on_commit
from simple_module_hosting.pipeline.tenancy import single_tenant_id
from sqlalchemy import false
from sqlalchemy.ext.asyncio import AsyncSession

from sm_billing.core import constants as c
from sm_billing.core import subjects
from sm_billing.core.context import BillingContext, billing_context


class BillingSubjectPolicy:
    """``ResourcePolicy`` for billing subject realtime subscriptions.

    Mirrors :func:`sm_billing.web.endpoints.views.billing_page`:

    * Every subscriber must be authenticated.
    * An organisation owner in billing-restore mode (suspended for non-payment)
      is admitted when the host binds that tenant to the realtime stream;
      multi-tenant hosts that do not bind suspended tenants fall back to
      polling on the billing page.
    * All other subscribers must hold ``billing.view``.
    """

    def filter(self, principal: ResourcePrincipal, action: str, stmt: Any) -> Any:
        if action != ACTION_VIEW or principal.user_id is None:
            return stmt.where(false())
        if principal.has(c.PERM_VIEW):
            return stmt
        return stmt.where(false())

    def can(self, principal: ResourcePrincipal, action: str, obj: Any) -> bool:
        if action != ACTION_VIEW or principal.user_id is None:
            return False
        if isinstance(obj, BillingContext) and obj.restore:
            return True
        return principal.has(c.PERM_VIEW)


BILLING_SUBJECT_POLICY = BillingSubjectPolicy()


async def authorize_billing(
    request: Request,
    principal: ResourcePrincipal,
    key: str | None,
) -> bool:
    """Authorize a browser SSE subscription to ``billing.subscription:<subject>``."""
    if not key or principal.user_id is None:
        return False
    sm = getattr(request.app.state, "sm", None)
    db_state = getattr(sm, "db", None)
    if db_state is None:
        return False
    async with db_state.session_factory() as db:
        ctx = await billing_context(request, db)
    if ctx is None or ctx.tenant_id != key:
        return False
    return BILLING_SUBJECT_POLICY.can(principal, ACTION_VIEW, ctx)


def register_realtime_channel(app: FastAPI) -> bool:
    """Register the billing channel when ``simple_module_realtime`` is installed and mounted."""
    try:
        from sm_realtime.contracts import ChannelSpec, register_channel
    except ImportError:
        return False
    if getattr(app.state, "sm_realtime", None) is None:
        return False
    spec = ChannelSpec(name=c.REALTIME_CHANNEL, authorize=authorize_billing)
    try:
        register_channel(app, spec)
    except ValueError:
        # Idempotent across in-process lifespan restarts.
        return True
    return True


def _publish_tenant(subject: str, app: FastAPI | None) -> str:
    """Resolve the realtime publish tenant for ``subject``."""
    if app is not None and subjects.kind(subject) == c.SUBJECT_MODE_USER:
        return single_tenant_id(app)
    return subjects.tenant_of(subject)


async def broadcast_subscription_updated(
    subject: str,
    *,
    event: str = c.REALTIME_EVENT_UPDATED,
    only: tuple[str, ...] = c.REALTIME_ONLY,
    tenant_id: str | None = None,
    to_others: bool = True,
) -> bool:
    """Best-effort async realtime invalidation via the web hub (local, and Redis if configured)."""
    try:
        from sm_realtime.contracts import broadcast
    except ImportError:
        return False
    await broadcast(
        c.REALTIME_CHANNEL,
        key=subject,
        event=event,
        only=only,
        to_others=to_others,
        tenant_id=tenant_id if tenant_id is not None else subjects.tenant_of(subject),
    )
    return True


async def _emit_subscription_updated(subject: str, tenant_id: str) -> None:
    await broadcast_subscription_updated(subject, tenant_id=tenant_id)


def notify_subscription_after_commit(
    db: AsyncSession,
    subject: str,
    *,
    app: FastAPI | None = None,
) -> None:
    """Broadcast a billing invalidation once ``db`` commits (nothing on rollback)."""
    tenant_id = _publish_tenant(subject, app)
    register_on_commit(db, partial(_emit_subscription_updated, subject, tenant_id))
