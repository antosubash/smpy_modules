"""``/notifications/unsubscribe/{token}``: RFC 8058 one-click email unsubscribe.

``GET`` verifies the signed token statelessly (no database statement, no state
mutation) and renders a minimal HTML confirmation form so mail scanners and
prefetchers never unsubscribe a user. ``POST`` accepts either the form submission
or a mailbox provider's ``List-Unsubscribe=One-Click`` request without CSRF or
session authentication, never logs the user in or sets a session cookie, and turns
email off for either the token's notification kind or all kinds (``*``).
"""

from __future__ import annotations

import logging
from html import escape
from typing import Any, Final

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from simple_module_core.access.tenancy import tenant_member_ids
from simple_module_core.access.user_directory import get_user_directory
from simple_module_db import finalize_session, no_tenant

from sm_notifications.core import constants, tokens
from sm_notifications.core.tenancy import (
    DEFAULT_TENANT,
    TenancyMode,
    mode_of,
    tenant_scope,
    valid_tenant,
)
from sm_notifications.delivery.strings import catalogue_locale, text
from sm_notifications.preferences import service as preferences_service

__all__ = ["HOST_SOURCES", "router"]

logger = logging.getLogger(__name__)

HOST_SOURCES: Final = frozenset({"subdomain", "fixed"})
"""``TenantMiddleware`` sources derived from the host rather than the visitor."""

_STYLE: Final = (
    "body{margin:0;background:#f4f4f5;color:#18181b;"
    "font:16px/1.5 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}"
    "main{max-width:28rem;margin:4rem auto;padding:2rem;background:#fff;border-radius:.5rem}"
    "h1{font-size:1.25rem;margin:0 0 1rem}"
    "button{font:inherit;padding:.5rem 1rem;border:0;border-radius:.375rem;"
    "background:#18181b;color:#fff;cursor:pointer}"
)

router = APIRouter()


def _locale_of(app: Any) -> str:
    settings = getattr(getattr(app.state, "sm", None), "settings", None)
    return catalogue_locale(str(getattr(settings, "i18n_default_locale", None) or "en"))


def _host_tenant(request: Request) -> str | None:
    """The tenant bound by the host, or ``None`` on a multi-tenant apex.

    Visitor-derived tenants (session, header, claim) never override the token's
    tenant: a member of org A clicking org B's link on the apex unsubscribes in B.
    """
    source = getattr(request.state, "tenant_source", None)
    if source in HOST_SOURCES:
        tenant = getattr(request.state, "tenant_id", None)
        return tenant if valid_tenant(tenant) else None
    if source is not None:
        return None
    if getattr(request.state, "user", None) is None:
        tenant = getattr(request.state, "tenant_id", None)
        if valid_tenant(tenant):
            return tenant
    if mode_of(request.app) is TenancyMode.SINGLE:
        return DEFAULT_TENANT
    return None


def _render_html(locale: str, *, title: str, message: str, button: str | None = None) -> str:
    safe_title = escape(title, quote=True)
    body = f"<p>{escape(message, quote=True)}</p>"
    if button is not None:
        safe_button = escape(button, quote=True)
        body += f'<form method="post"><button type="submit">{safe_button}</button></form>'
    return (
        "<!doctype html>"
        f'<html lang="{escape(locale, quote=True)}">'
        '<head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="robots" content="noindex">'
        f"<title>{safe_title}</title><style>{_STYLE}</style></head>"
        f"<body><main><h1>{safe_title}</h1>{body}</main></body></html>"
    )


def _response(
    request: Request,
    *,
    message_key: str,
    status_code: int = 200,
    with_button: bool = False,
) -> HTMLResponse:
    locale = _locale_of(request.app)
    title = text("unsubscribe.title", locale)
    message = text(f"unsubscribe.{message_key}", locale)
    button = text("unsubscribe.button", locale) if with_button else None
    return HTMLResponse(
        _render_html(locale, title=title, message=message, button=button),
        status_code=status_code,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex",
            "Content-Language": locale,
        },
    )


def _verify_request(request: Request, token: str) -> tokens.UnsubscribeClaims | HTMLResponse:
    result = tokens.verify(request.app, token, resolved_tenant=_host_tenant(request))
    if result.status is tokens.TokenStatus.EXPIRED:
        return _response(request, message_key="expired", status_code=410)
    if result.status is not tokens.TokenStatus.VALID or result.claims is None:
        return _response(request, message_key="invalid", status_code=400)
    return result.claims


async def _recipient_exists(app: Any, db: Any, *, tenant_id: str, user_id: str) -> bool:
    """Whether ``user_id`` still exists and belongs to ``tenant_id`` (fail closed)."""
    found = await get_user_directory(app).get_many(db, [user_id])
    if user_id not in found:
        return False
    if tenant_id == DEFAULT_TENANT and mode_of(app) is TenancyMode.SINGLE:
        return True
    members = await tenant_member_ids(app, db, tenant_id, [user_id])
    return members is not None and user_id in members


@router.get(
    constants.UNSUBSCRIBE_PATH_SUFFIX,
    response_class=HTMLResponse,
    include_in_schema=False,
)
async def unsubscribe_page(request: Request, token: str) -> HTMLResponse:
    verified = _verify_request(request, token)
    if isinstance(verified, HTMLResponse):
        return verified
    key = "intro_all" if verified.scope == constants.UNSUBSCRIBE_SCOPE_ALL else "intro_kind"
    return _response(request, message_key=key, status_code=200, with_button=True)


@router.post(
    constants.UNSUBSCRIBE_PATH_SUFFIX,
    response_class=HTMLResponse,
    include_in_schema=False,
)
async def unsubscribe_one_click(request: Request, token: str) -> HTMLResponse:
    verified = _verify_request(request, token)
    if isinstance(verified, HTMLResponse):
        return verified
    kind = None if verified.scope == constants.UNSUBSCRIBE_SCOPE_ALL else verified.scope
    try:
        with no_tenant(), tenant_scope(verified.tenant_id):
            async with request.app.state.sm.db.session_factory() as db:
                if await _recipient_exists(
                    request.app, db, tenant_id=verified.tenant_id, user_id=verified.user_id
                ):
                    await preferences_service.disable_email(db, verified.user_id, kind)
                await finalize_session(db)
    except Exception as exc:
        logger.error("notifications: unsubscribe failed (%s)", type(exc).__name__)
        return _response(request, message_key="error", status_code=503, with_button=True)
    return _response(request, message_key="done", status_code=200)
