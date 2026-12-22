"""Which tenant a news request runs in, and the refusal when there is none.

The rules are the framework's (``simple_module_hosting.pipeline.module_tenancy``): a
single-tenant host runs in :data:`DEFAULT_TENANT`; a multi-tenant one in the tenant
upstream resolved, else the admin surface answers 403 ``tenant_required`` and the public
one the same 404 an unknown slug gets. A tenant already on the request always wins (#192).
:func:`install_guard` refuses an ORM statement or flush on a news table with no tenant
bound (#335); ``text()`` statements still need their own ``tenant_id`` predicate.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import HTTPException, Request
from simple_module_core.access.tenancy import TenancyMode
from simple_module_db import DEFAULT_TENANT_ID as DEFAULT_TENANT
from simple_module_db import current_tenant_id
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
    "search_tenant",
    "tenancy",
    "tenant_scope",
    "upstream_tenant",
    "valid_tenant",
    "vary_on_tenant",
]


_log = logging.getLogger(__name__)


def _not_found() -> Exception:
    return HTTPException(status_code=404, detail="Article not found")


tenancy = ModuleTenancy("news", require_user=False, on_not_found=_not_found)

all_tenants = tenancy.all_tenants
ALL_TENANTS = tenancy.all_tenants_option
bind_admin = tenancy.bind_admin
bind_public = tenancy.bind_public
bound_tenant = tenancy.bound
mode_of = tenancy.mode_of
request_mode = tenancy.request_mode
request_vary = tenancy.request_vary
resolve_admin = tenancy.resolve_admin
resolve_public = tenancy.resolve_public
scope_mode = tenancy.scope_mode
tenant_scope = tenancy.scope
vary_on_tenant = tenancy.vary_on_tenant


def configure(app: Any) -> TenancyMode:
    """The framework's ``configure``, plus a warning when ``public_base_url`` would send
    every tenant's links to one origin."""
    mode = tenancy.configure(app)
    settings = getattr(getattr(app.state, "news", None), "settings", None)
    if mode is TenancyMode.MULTI and getattr(settings, "public_base_url", ""):
        _log.warning(
            "news: public_base_url is set on a multi-tenant host, so every "
            "tenant's canonical, feed and sitemap links point at %s. Leave it "
            "blank to build them from each request's host",
            settings.public_base_url,
        )
    return mode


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


def search_tenant() -> str:
    """The tenant a cross-module read runs in: the one bound for this request,
    else 403 ``tenant_required`` (#210).

    Pagebuilder's tables are filtered only while a tenant is bound, so the
    read pins one itself. The bound tenant is :func:`bind_admin`'s, which
    already applied :func:`resolve_admin`'s rule — upstream tenant first,
    :data:`DEFAULT_TENANT` only for a genuinely single-tenant request. With
    nothing bound there is no request to tell the mode from, and falling back
    to the default would read that tenant's pages and media on a multi-tenant
    host, so it refuses instead.
    """
    tenant = current_tenant_id.get()
    if valid_tenant(tenant):
        return tenant
    raise HTTPException(status_code=403, detail=TENANT_REQUIRED)


def install_guard(sync_session_class: Any) -> None:
    """Refuse news ORM work with no tenant bound. Idempotent."""
    from news.models._base import Base

    tenancy.install_guard(sync_session_class, Base)
