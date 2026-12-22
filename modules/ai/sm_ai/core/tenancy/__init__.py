"""Which tenant an ai statement runs in, and the refusal when there is none.

Every
tenant-owned ai table carries the framework's ``MultiTenantMixin``;
:func:`install_guard` / :func:`install_tenant_guard` ensures any unbound ORM
statement against ``sm_ai`` tables fails closed with :class:`TenantUnbound`.

The rules are the framework's
(``simple_module_hosting.pipeline.module_tenancy``); this names the module's errors.
"""

from __future__ import annotations

from typing import Any, Final

from fastapi import HTTPException
from simple_module_core.access.tenancy import TenancyMode
from simple_module_db import DEFAULT_TENANT_ID as DEFAULT_TENANT
from simple_module_db import is_valid_tenant_id as valid_tenant
from simple_module_hosting.pipeline.module_tenancy import ModuleTenancy
from simple_module_hosting.pipeline.module_tenancy import TenantUnboundError as TenantUnbound

from sm_ai.core.constants import PACKAGE

__all__ = [
    "ALL_TENANTS",
    "DEFAULT_TENANT",
    "TenancyMode",
    "TenantRequired",
    "TenantUnbound",
    "all_tenants",
    "bind_admin",
    "bound_tenant",
    "configure",
    "install_guard",
    "install_tenant_guard",
    "mode_of",
    "request_mode",
    "resolve_admin",
    "tenancy",
    "tenant_scope",
    "valid_tenant",
]


class TenantRequired(HTTPException):
    """A multi-tenant host, and a signed-in request with no active organisation."""

    code: Final = "tenant_required"

    def __init__(
        self,
        detail: str = "No organisation is active for this account",
    ) -> None:
        super().__init__(status_code=403, detail=detail)


tenancy = ModuleTenancy("ai", state_attr=PACKAGE, on_required=TenantRequired)

all_tenants = tenancy.all_tenants
ALL_TENANTS = tenancy.all_tenants_option
bind_admin = tenancy.bind_admin
bound_tenant = tenancy.bound
configure = tenancy.configure
mode_of = tenancy.mode_of
request_mode = tenancy.request_mode
resolve_admin = tenancy.resolve_admin
tenant_scope = tenancy.scope


def install_guard(sync_session_class: Any) -> None:
    """Refuse ai ORM work with no tenant bound. Idempotent."""
    from sm_ai.models._base import Base

    tenancy.install_guard(sync_session_class, Base)


install_tenant_guard = install_guard
