"""Whether notifications runs single- or multi-tenant, read off the built stack.

Split out of :mod:`sm_notifications.core.tenancy`, which re-exports every name here.
Mirrors ``sm_events.core.tenancy._mode`` (records' tenancy plan, §A.3).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from enum import StrEnum
from typing import Any, Final

from simple_module_hosting.pipeline.tenancy import single_tenant_id, tenancy_mode

from sm_notifications.core import constants

__all__ = [
    "DEFAULT_TENANT",
    "TenancyMode",
    "configure",
    "detect_mode",
    "mode_of",
    "mounted",
    "request_mode",
    "scope_mode",
    "tenant_header",
]

logger = logging.getLogger("sm_notifications.core.tenancy")

_PACKAGE: Final = "notifications"
"""The prefix of this file's messages."""

DEFAULT_TENANT: Final = "default"
"""The tenant of a single-tenant host, and of every row that predates tenancy."""


class TenancyMode(StrEnum):
    SINGLE = "single"
    MULTI = "multi"


_KNOWN_KWARGS: Final = frozenset({"fixed", "header"})

_UNREADABLE: Final = (
    "{pkg}: cannot read the app's middleware stack (app.user_middleware, or "
    "its entries' .cls, is gone), so it cannot tell a single-tenant host from "
    "a multi-tenant one. Refusing to guess: a wrong 'single' leaves every "
    "read unfiltered (#125)"
)


def _tenant_middleware(app: Any) -> Any:
    """The ``TenantMiddleware`` entry of the built stack, or ``None``."""
    from simple_module_hosting.pipeline.middleware import TenantMiddleware
    from starlette.applications import Starlette

    entries = getattr(app, "user_middleware", None)
    if entries is None or any(not hasattr(e, "cls") for e in entries):
        if isinstance(app, Starlette):
            raise RuntimeError(_UNREADABLE.format(pkg=_PACKAGE))
        return None
    return next(
        (e for e in entries if isinstance(e.cls, type) and issubclass(e.cls, TenantMiddleware)),
        None,
    )


def _kwargs(entry: Any) -> dict[str, Any] | None:
    """*entry*'s keywords, or ``None`` when their shape is not one read here."""
    kwargs = getattr(entry, "kwargs", None)
    if not isinstance(kwargs, Mapping) or getattr(entry, "args", ()):
        return None
    return dict(kwargs) if set(kwargs) <= _KNOWN_KWARGS else None


def _fixed_tenant(entry: Any) -> str | None:
    """The tenant a single-tenant host pins every request to, or ``None``."""
    return (_kwargs(entry) or {}).get("fixed") if entry else None


def _opaque_middleware(app: Any) -> bool:
    """Whether the stack has an entry built by a factory rather than a class."""
    return any(not isinstance(e.cls, type) for e in getattr(app, "user_middleware", None) or ())


def _framework_mode(app: Any) -> TenancyMode | None:
    """The framework's own public answer, or ``None`` without one."""
    if str(tenancy_mode(app)) == TenancyMode.MULTI:
        return TenancyMode.MULTI
    return TenancyMode.SINGLE if getattr(app.state, "sm", None) is not None else None


def mounted(scope: Mapping[str, Any]) -> bool:
    """Whether this request reached the app through a parent's ``Mount``."""
    outer = scope.get("app_root_path")
    return outer is not None and scope.get("root_path", "") != outer


def scope_mode(app: Any, scope: Mapping[str, Any], stored: TenancyMode) -> TenancyMode:
    """*stored* (the app's mode), unless it says ``SINGLE`` for a mounted app
    the framework has no answer for."""
    ambiguous = mounted(scope) and _framework_mode(app) is None
    return TenancyMode.MULTI if stored is TenancyMode.SINGLE and ambiguous else stored


def request_mode(request: Any, stored: TenancyMode) -> TenancyMode:
    """:func:`scope_mode` for a ``Request``."""
    return scope_mode(request.app, getattr(request, "scope", None) or {}, stored)


def pinned_tenants(app: Any) -> dict[str, str]:
    """Every tenant the host pins its requests to, keyed by where the pin is."""
    pins = (
        {"default_tenant": single_tenant_id(app)}
        if _framework_mode(app) is TenancyMode.SINGLE
        else {}
    )
    fixed = _fixed_tenant(_tenant_middleware(app))
    if fixed is not None:
        pins["fixed"] = fixed
    return pins


_PIN_SHOWN: Final = {
    "default_tenant": "default_tenant={!r}",
    "fixed": "TenantMiddleware(fixed={!r})",
}


def stray_pins(app: Any) -> str | None:
    """The host's pins to a tenant other than ``DEFAULT_TENANT``, or ``None``."""
    stray = [
        _PIN_SHOWN[source].format(tenant)
        for source, tenant in pinned_tenants(app).items()
        if tenant != DEFAULT_TENANT
    ]
    return " and ".join(stray) or None


def detect_mode(app: Any) -> TenancyMode:
    """``MULTI`` iff ``TenantMiddleware`` is in the stack and resolves tenants
    per request; a ``fixed`` one is a single-tenant host."""
    entry = _tenant_middleware(app)
    framework = _framework_mode(app)
    if framework is TenancyMode.MULTI:
        return TenancyMode.MULTI
    if entry is not None:
        if _kwargs(entry) is None:
            return TenancyMode.MULTI
        return TenancyMode.SINGLE if _fixed_tenant(entry) else TenancyMode.MULTI
    if framework is None and _opaque_middleware(app):
        return TenancyMode.MULTI
    return TenancyMode.SINGLE


def _warn_if_unrecognised(app: Any) -> None:
    entry = _tenant_middleware(app)
    if entry is not None and _kwargs(entry) is None:
        logger.warning(
            "%s: TenantMiddleware was installed with arguments this version does not "
            "recognise (args=%r, kwargs=%r); running multi-tenant so reads stay filtered",
            _PACKAGE,
            getattr(entry, "args", None),
            getattr(entry, "kwargs", None),
        )


def tenant_header(app: Any) -> str | None:
    """The header that middleware resolves a tenant from, or ``None``."""
    kwargs = getattr(_tenant_middleware(app), "kwargs", None)
    header = kwargs.get("header") if isinstance(kwargs, Mapping) else None
    return header or None


def configure(app: Any) -> TenancyMode:
    """Detect the mode once, store it on the services container, and warn on drift."""
    stray = stray_pins(app)
    if stray is not None:
        raise RuntimeError(
            f"notifications: the host pins every request to {stray}, but notifications "
            f"runs a single-tenant host in {DEFAULT_TENANT!r}. Unset default_tenant and any "
            f"TenantMiddleware(fixed=...), set them "
            f"to {DEFAULT_TENANT!r}, or turn multi_tenant on"
        )
    mode = detect_mode(app)
    _warn_if_unrecognised(app)
    services = getattr(app.state, constants.PACKAGE, None)
    if services is not None:
        services.tenancy = mode
        services.tenant_header = tenant_header(app)
    host = getattr(getattr(app.state, "host", None), "settings", None)
    if getattr(host, "multi_tenant", False) is True and mode is TenancyMode.SINGLE:
        logger.warning(
            "notifications: the host setting multi_tenant is on but the middleware stack has no "
            "TenantMiddleware, so notifications runs single-tenant. The stack is built once, when "
            "the process starts: restart it to apply the setting"
        )
    return mode


def mode_of(app: Any) -> TenancyMode:
    """The stored mode, or a fresh detection before ``on_startup`` has run."""
    services = getattr(app.state, constants.PACKAGE, None)
    mode = getattr(services, "tenancy", None)
    return mode if isinstance(mode, TenancyMode) else detect_mode(app)
