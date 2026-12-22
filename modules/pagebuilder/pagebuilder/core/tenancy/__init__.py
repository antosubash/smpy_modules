"""Which tenant a pagebuilder request runs in, and the refusal when there is none.

The rules are the framework's (``simple_module_hosting.pipeline.module_tenancy``): a
single-tenant host runs in :data:`DEFAULT_TENANT`; a multi-tenant one in the tenant
upstream resolved, else the admin surface answers 403 ``tenant_required`` and the public
one the same 404 an unknown slug gets. A tenant already on the request always wins (#192).
:func:`install_guard` refuses an ORM statement or flush on a pagebuilder table with no tenant
bound (#335); ``text()`` statements still need their own ``tenant_id`` predicate.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from fastapi import HTTPException, Request
from simple_module_core.access.tenancy import TenancyMode
from simple_module_db import DEFAULT_TENANT_ID as DEFAULT_TENANT
from simple_module_db import is_valid_tenant_id as valid_tenant
from simple_module_db.models.listeners import TenantIsolationError
from simple_module_hosting.pipeline.module_tenancy import (
    TENANT_REQUIRED,
    ModuleTenancy,
    detect_mode,
    upstream_tenant,
)
from simple_module_hosting.pipeline.module_tenancy import TenantUnboundError as TenantUnbound

__all__ = [
    "ALL_TENANTS",
    "DEFAULT_TENANT",
    "TENANT_REQUIRED",
    "TenancyMode",
    "TenantIsolationError",
    "TenantUnbound",
    "all_tenants",
    "bind_admin",
    "bind_public",
    "bind_public_viewer",
    "bound_tenant",
    "configure",
    "detect_mode",
    "install_guard",
    "mode_of",
    "request_mode",
    "request_vary",
    "resolve_admin",
    "resolve_public",
    "scope_mode",
    "tenancy",
    "tenant_scope",
    "upstream_tenant",
    "valid_tenant",
    "vary_on_tenant",
]


def _not_found() -> Exception:
    return HTTPException(status_code=404, detail="Page not found")


tenancy = ModuleTenancy("pagebuilder", require_user=False, on_not_found=_not_found)

all_tenants = tenancy.all_tenants
ALL_TENANTS = tenancy.all_tenants_option
bind_admin = tenancy.bind_admin
bind_public = tenancy.bind_public
bound_tenant = tenancy.bound
configure = tenancy.configure
mode_of = tenancy.mode_of
request_mode = tenancy.request_mode
request_vary = tenancy.request_vary
resolve_admin = tenancy.resolve_admin
resolve_public = tenancy.resolve_public
scope_mode = tenancy.scope_mode
tenant_scope = tenancy.scope
vary_on_tenant = tenancy.vary_on_tenant


async def bind_public_viewer(request: Request) -> AsyncIterator[str | None]:
    """:func:`bind_public` for the page viewer: ``None`` instead of raising.

    The viewer answers a request that resolved no tenant with its own branded
    404 rather than the host's error page (#89) — rendered *without* a site
    layout, because there is no tenant to read one from, and never the
    default tenant's, which would brand another organisation's address with
    the default site. Nothing is bound in that case, so the endpoint must not
    query.
    """
    tenant = resolve_public(request)
    if tenant is None:
        yield None
        return
    with tenant_scope(tenant):
        yield tenant


def install_guard(sync_session_class: Any) -> None:
    """Refuse pagebuilder ORM work with no tenant bound. Idempotent."""
    from pagebuilder.models._base import Base

    tenancy.install_guard(sync_session_class, Base)
