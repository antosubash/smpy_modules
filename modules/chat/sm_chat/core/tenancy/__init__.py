"""Which tenant a chat request runs in, and the refusal when there is none.

``sm_chat`` owns no
database tables of its own (it reuses ``sm_ai``'s thread tables), so it binds
the request tenant at every entry point without needing a separate ORM guard.

The rules are the framework's
(``simple_module_hosting.pipeline.module_tenancy``); this names the module's errors.
"""

from __future__ import annotations

from typing import Final

from fastapi import HTTPException
from simple_module_core.access.tenancy import TenancyMode
from simple_module_db import DEFAULT_TENANT_ID as DEFAULT_TENANT
from simple_module_db import is_valid_tenant_id as valid_tenant
from simple_module_hosting.pipeline.module_tenancy import ModuleTenancy
from simple_module_hosting.pipeline.module_tenancy import TenantUnboundError as TenantUnbound

from sm_chat.core.constants import PACKAGE

__all__ = [
    "DEFAULT_TENANT",
    "TenancyMode",
    "TenantRequired",
    "TenantUnbound",
    "bind_admin",
    "bound_tenant",
    "configure",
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


tenancy = ModuleTenancy("chat", state_attr=PACKAGE, on_required=TenantRequired)

bind_admin = tenancy.bind_admin
bound_tenant = tenancy.bound
configure = tenancy.configure
mode_of = tenancy.mode_of
request_mode = tenancy.request_mode
resolve_admin = tenancy.resolve_admin
tenant_scope = tenancy.scope
