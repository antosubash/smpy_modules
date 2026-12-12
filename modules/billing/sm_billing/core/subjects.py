"""Billing subjects: who a plan, a counter and a quota belong to.

A subject is the string every billing table keys on (the ``tenant_id``
columns). On a tenant-mode host it is the tenant id, or ``"default"`` on a
single-tenant host. In user mode it is ``"user:<uuid>"``, so a signed-in user
holds their own subscription and usage.
"""

from __future__ import annotations

import uuid
from typing import Any

from simple_module_db.scoping.tenancy import DEFAULT_TENANT_ID
from simple_module_hosting.pipeline.tenancy import single_tenant_id
from sqlalchemy import String, cast, literal, select
from tenants.models import Tenant
from users.models import User

from sm_billing.core import constants as c
from sm_billing.core.errors import BillingError
from sm_billing.core.subject_keys import (
    SubjectKind,
    kind,
    subject_for_tenant,
    subject_for_user,
    subject_mode,
    tenant_of,
    user_uuid,
)
from sm_billing.subscriptions.lifecycle import is_multi_tenant

__all__ = [
    "SubjectKind",
    "host_tenant",
    "kind",
    "subject_for_tenant",
    "subject_for_user",
    "subject_mode",
    "tenant_of",
    "user_uuid",
]


def host_tenant(subject: str, app: Any | None) -> str:
    """Resolve the host tenant scope for ``subject`` (maps user subjects to single-tenant id)."""
    if app is not None and kind(subject) == c.SUBJECT_MODE_USER:
        return single_tenant_id(app)
    return tenant_of(subject)


def for_request(request: Any) -> str:
    """The subject a request bills.

    Tenant mode: the request's tenant, else ``"default"`` on a single-tenant
    host, else 403 ``tenant_required``. User mode: the signed-in user, else
    401 ``subject_required`` — never ``"default"``, which would bill every
    anonymous caller to one shared counter.
    """
    if subject_mode(request.app) == c.SUBJECT_MODE_USER:
        user = getattr(request.state, "user", None)
        if user is None:
            raise BillingError("subject_required", 401)
        return subject_for_user(user.id)
    tenant_id = getattr(request.state, "tenant_id", None)
    if tenant_id:
        return subject_for_tenant(tenant_id)
    if not is_multi_tenant(request.app):
        return DEFAULT_TENANT_ID
    raise BillingError("tenant_required", 403)


def user_key() -> Any:
    """SQL for ``subject_for_user(users_user.id)``: the join key to a subject column.

    The GUID column is the dashed string on SQLite and a native uuid on
    Postgres; both cast to the dashed text ``subject_for_user`` writes.
    """
    return literal(c.USER_SUBJECT_PREFIX, String).concat(cast(User.id, String))


def can_hold(subject: str, plan: Any) -> bool:
    """Whether ``subject`` may subscribe to ``plan``: a user has no seats to price."""
    per_seat = plan.pricing_model == c.PricingModel.PER_SEAT
    return not (per_seat and kind(subject) == c.SUBJECT_MODE_USER)


async def exists(db: Any, subject: str) -> bool:
    if subject == DEFAULT_TENANT_ID:
        return True
    if kind(subject) == c.SUBJECT_MODE_USER:
        user_id = user_uuid(subject)
        return user_id is not None and await db.get(User, user_id) is not None
    return await db.get(Tenant, subject) is not None


def user_display_name(email: str | None, full_name: str | None, user_id: uuid.UUID) -> str:
    """Stable non-empty label for a user even when ``email`` is null (0.0.51+ OAuth users)."""
    return email or full_name or str(user_id)


async def names(db: Any, subjects: list[str]) -> dict[str, tuple[str, str]]:
    """Subject -> (display name, slug). A user gives ``(email or full_name or id, "")``."""
    out: dict[str, tuple[str, str]] = {subject: (subject, "") for subject in subjects}
    users: dict[uuid.UUID, str] = {}
    tenant_ids: list[str] = []
    for subject in subjects:
        if kind(subject) == c.SUBJECT_MODE_USER:
            user_id = user_uuid(subject)
            if user_id is not None:
                users[user_id] = subject
        elif subject != DEFAULT_TENANT_ID:
            tenant_ids.append(subject)
    # Two queries however long the list (the usage overview names every row).
    if users:
        stmt = select(User.id, User.email, User.full_name).where(User.id.in_(list(users)))
        for user_id, email, full_name in (await db.execute(stmt)).all():
            uid = uuid.UUID(str(user_id))
            out[users[uid]] = (user_display_name(email, full_name, uid), "")
    if tenant_ids:
        stmt = select(Tenant.id, Tenant.name, Tenant.slug).where(Tenant.id.in_(tenant_ids))
        for tenant_id, name, slug in (await db.execute(stmt)).all():
            out[tenant_id] = (name, slug)
    return out
