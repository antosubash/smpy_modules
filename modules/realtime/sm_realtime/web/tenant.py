"""Resolve the tenant for realtime requests."""

from fastapi import Request
from simple_module_core.access.tenancy import TenancyMode, request_tenant_id
from simple_module_hosting.pipeline.tenancy import single_tenant_id, tenancy_mode


def resolve_request_tenant(request: Request) -> str | None:
    tenant = request_tenant_id(request)
    if tenant is not None:
        return tenant
    if tenancy_mode(request.app) is TenancyMode.MULTI:
        return None
    return single_tenant_id(request.app)
