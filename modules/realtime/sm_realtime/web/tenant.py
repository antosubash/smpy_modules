"""Resolve the tenant for realtime requests."""

from fastapi import Request
from simple_module_core.access.tenancy import TenancyMode, request_tenant_id
from simple_module_hosting.pipeline.tenancy import single_tenant_id, tenancy_mode


def resolve_request_tenant(request: Request) -> str | None:
    mode = tenancy_mode(request.app)
    if (
        mode is TenancyMode.MULTI
        and getattr(request.state, "tenant_source", None) == "subdomain"
        and getattr(request.state, "tenant_role", None) is None
    ):
        # Public routes can receive a tenant bound by hostname without membership.
        return None
    tenant = request_tenant_id(request)
    if tenant is not None:
        return tenant
    if mode is TenancyMode.MULTI:
        return None
    return single_tenant_id(request.app)
