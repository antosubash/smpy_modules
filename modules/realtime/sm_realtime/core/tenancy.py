"""Tenant resolution for publish calls in both web and worker processes."""

import os
from functools import cache

from fastapi import FastAPI
from simple_module_core.access.tenancy import TenancyMode
from simple_module_db import DEFAULT_TENANT_ID, current_tenant_id
from simple_module_hosting import merge_host_settings
from simple_module_hosting.config.settings import Settings
from simple_module_hosting.pipeline.tenancy import single_tenant_id, tenancy_mode

_web_tenancy: tuple[TenancyMode, str] | None = None


@cache
def _worker_host_settings() -> Settings:
    """Share the worker's startup settings between tenancy and Redis."""
    return merge_host_settings()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_worker_host_settings.cache_clear)


class TenantUnbound(RuntimeError):  # noqa: N818 - public contract name
    """Raised when a multi-tenant publish has no explicit or bound tenant."""


def configure_publish_tenancy(app: FastAPI | None) -> None:
    """Capture the host's effective tenancy at startup, or clear it at shutdown."""
    global _web_tenancy
    _web_tenancy = None if app is None else (tenancy_mode(app), single_tenant_id(app))


def resolve_publish_tenant(explicit: str | None) -> str:
    if explicit is not None:
        return explicit
    bound = current_tenant_id.get()
    if bound is not None:
        return bound

    if _web_tenancy is None:
        settings = _worker_host_settings()
        multi = settings.multi_tenant
        default = settings.default_tenant or DEFAULT_TENANT_ID
    else:
        mode, default = _web_tenancy
        multi = mode == TenancyMode.MULTI

    if multi:
        raise TenantUnbound("Realtime publish requires an explicit or bound tenant")
    return default
