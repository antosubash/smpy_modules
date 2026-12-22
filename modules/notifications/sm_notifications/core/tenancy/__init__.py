"""Which tenant a notifications statement runs in, and the refusal when there is none.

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

from sm_notifications.core.constants import NOT_FOUND_DETAIL, PACKAGE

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
    "install_guard",
    "mode_of",
    "request_mode",
    "resolve_admin",
    "resolve_public",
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


def _not_found() -> Exception:
    return HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)


tenancy = ModuleTenancy(
    "notifications", state_attr=PACKAGE, on_required=TenantRequired, on_not_found=_not_found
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
tenant_scope = tenancy.scope


def install_guard(sync_session_class: Any) -> None:
    """Refuse notifications ORM work with no tenant bound. Idempotent."""
    from sm_notifications.models._base import Base

    tenancy.install_guard(sync_session_class, Base)
