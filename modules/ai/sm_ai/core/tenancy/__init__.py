"""Which tenant an ai statement runs in, and the refusal when there is none.

Mirrors ``sm_events.core.tenancy`` (records' tenancy plan, §A). Every
tenant-owned ai table carries the framework's ``MultiTenantMixin``;
:func:`install_guard` / :func:`install_tenant_guard` ensures any unbound ORM
statement against ``sm_ai`` tables fails closed with :class:`TenantUnbound`.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from typing import Any, Final

from fastapi import HTTPException, Request
from simple_module_db import is_valid_tenant_id, tenant_context
from simple_module_db.models.listeners import TenantIsolationError, current_tenant_id

from sm_ai.core.tenancy._mode import (
    DEFAULT_TENANT,
    TenancyMode,
    configure,
    detect_mode,
    mode_of,
    request_mode,
    tenant_header,
)

__all__ = [
    "ALL_TENANTS",
    "DEFAULT_TENANT",
    "TENANT_RE",
    "TenancyMode",
    "TenantRequired",
    "TenantUnbound",
    "all_tenants",
    "bind_admin",
    "bound_tenant",
    "configure",
    "detect_mode",
    "install_guard",
    "install_tenant_guard",
    "mode_of",
    "resolve_admin",
    "tenant_header",
    "tenant_scope",
    "valid_tenant",
]

ALL_TENANTS: Final = "ai_all_tenants"
"""Execution option marking an **explicit** cross-tenant read (e.g. retention beat)."""

TENANT_RE: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,49}$")


class TenantUnbound(RuntimeError):  # noqa: N818 - matches cross-module tenancy parity
    """An ai statement ran with no tenant bound."""


class TenantRequired(HTTPException):
    """A multi-tenant host, and a signed-in request with no active organisation."""

    code: Final = "tenant_required"

    def __init__(
        self,
        detail: str = "No organisation is active for this account",
    ) -> None:
        super().__init__(status_code=403, detail=detail)


def valid_tenant(value: object) -> bool:
    """The framework's own check (``fullmatch``, and never ``"platform"``)."""
    return is_valid_tenant_id(value)


@contextmanager
def tenant_scope(tenant_id: str) -> Iterator[str]:
    """Bind ``tenant_id`` for the block, and always unbind it.

    Re-entering the tenant already bound is a no-op. Binding a *different* one
    is refused with ``TenantIsolationError``.
    """
    if not valid_tenant(tenant_id):
        raise ValueError(f"not a valid tenant id: {tenant_id!r}")
    current = current_tenant_id.get()
    if current is not None and current != tenant_id:
        raise TenantIsolationError(
            f"cannot bind tenant {tenant_id!r} inside a scope bound to {current!r}"
        )
    with tenant_context(tenant_id):
        yield tenant_id


def bound_tenant() -> str:
    """The tenant this code runs in; :class:`TenantUnbound` if there is none."""
    tenant = current_tenant_id.get()
    if tenant is None:
        raise TenantUnbound("no tenant is bound for this ai operation")
    return tenant


def _resolved(request: Any) -> str | None:
    """The tenant something upstream already chose for this request, or ``None``."""
    tenant = getattr(request.state, "tenant_id", None)
    if valid_tenant(tenant):
        return tenant
    bound = current_tenant_id.get()
    return bound if valid_tenant(bound) else None


def resolve_admin(request: Any) -> str:
    """The authenticated surface's tenant (single-tenant defaults to ``default``;
    multi-tenant requires an authenticated user with an active organisation)."""
    single = mode_of(request.app) is TenancyMode.SINGLE
    if not single and getattr(request.state, "user", None) is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    tenant = _resolved(request)
    if tenant is None and request_mode(request, mode_of(request.app)) is TenancyMode.SINGLE:
        return DEFAULT_TENANT
    if tenant is None:
        raise TenantRequired(
            "no organisation is active for this account; pick one (or have an "
            "administrator assign one) before using ai on a multi-tenant host"
        )
    return tenant


async def bind_admin(request: Request) -> AsyncIterator[str]:
    """Router dependency: binds the request's tenant for the whole request.

    Must be **first** in a router's ``dependencies`` so ``get_db`` commits while
    the tenant is still bound.
    """
    with tenant_scope(resolve_admin(request)) as tenant:
        yield tenant


def all_tenants(stmt: Any) -> Any:
    """Tag ``stmt`` as a deliberate cross-tenant read, past :func:`install_guard`."""
    return stmt.execution_options(**{ALL_TENANTS: True})


def install_guard(sync_session_class: Any) -> None:
    """Refuse ai ORM work with no tenant bound. Idempotent."""
    from sm_ai.core.tenancy._guard import install

    install(sync_session_class)


install_tenant_guard = install_guard
