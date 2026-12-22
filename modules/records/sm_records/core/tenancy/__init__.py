"""Which tenant a records statement runs in, and the refusal when there is none.

The rules are the framework's (``simple_module_hosting.pipeline.module_tenancy``); this
names records' errors. A single-tenant host runs in :data:`DEFAULT_TENANT`; a multi-tenant
one in the tenant upstream resolved, else the admin surface answers ``tenant_required``
(#112) and the public one the 404 an unknown type gets. :func:`tenant_scope` never
rebinds a different tenant: a loop over tenants opens a fresh session for each.

:func:`install_guard` makes "bound" an invariant for ORM statements only: Core statements
over ``__table__``, ``text()`` and DML still need an explicit ``tenant_id`` predicate.
"""

from __future__ import annotations

from typing import Any

from simple_module_core.access.tenancy import TenancyMode
from simple_module_db import DEFAULT_TENANT_ID as DEFAULT_TENANT
from simple_module_db import is_valid_tenant_id as valid_tenant
from simple_module_hosting.pipeline.module_tenancy import ModuleTenancy, detect_mode, tenant_header
from simple_module_hosting.pipeline.module_tenancy import TenantUnboundError as TenantUnbound

from sm_records.core.constants import PACKAGE
from sm_records.records.services.errors import TenantRequired

__all__ = [
    "ALL_TENANTS",
    "DEFAULT_TENANT",
    "TenancyMode",
    "TenantRequired",
    "TenantUnbound",
    "all_tenants",
    "bind_admin",
    "bind_public",
    "bound_tenant",
    "configure",
    "detect_mode",
    "install_guard",
    "mode_of",
    "request_mode",
    "resolve_admin",
    "resolve_public",
    "scope_mode",
    "tenancy",
    "tenant_header",
    "tenant_scope",
    "valid_tenant",
    "view_props",
]


def _not_found() -> Exception:
    from sm_records.records.services.errors import NotFound
    from sm_records.records.services.public import NOT_FOUND

    return NotFound(NOT_FOUND)


tenancy = ModuleTenancy(
    "records", state_attr=PACKAGE, on_required=TenantRequired, on_not_found=_not_found
)

all_tenants = tenancy.all_tenants
ALL_TENANTS = tenancy.all_tenants_option
bind_admin = tenancy.bind_admin
bind_public = tenancy.bind_public
bound_tenant = tenancy.bound
configure = tenancy.configure
mode_of = tenancy.mode_of
request_mode = tenancy.request_mode
resolve_admin = tenancy.resolve_admin
resolve_public = tenancy.resolve_public
scope_mode = tenancy.scope_mode
tenant_scope = tenancy.scope


def view_props(request: Any) -> dict[str, str]:
    """``tenant`` and ``tenancy_mode`` for every records screen, so the UI can say which
    tenant an admin is working in. Called inside :func:`bind_admin`'s scope."""
    return {"tenant": bound_tenant(), "tenancy_mode": request_mode(request).value}


def install_guard(sync_session_class: Any) -> None:
    """Refuse records ORM work with no tenant bound. Idempotent."""
    from sm_records.models._base import Base

    tenancy.install_guard(sync_session_class, Base)
