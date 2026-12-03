"""Inertia shared props exposing chat drawer availability for permitted users."""

from __future__ import annotations

from fastapi import Request
from simple_module_core.access.permissions import grants
from simple_module_hosting.auth.permissions import ensure_resolved_permissions
from simple_module_hosting.auth.token_guard import is_token_principal

from sm_chat.core import constants
from sm_chat.core.settings import current_settings


async def chat_shared_props(request: Request) -> dict[str, dict[str, bool]]:
    """Return ``{"chat": {"enabled": True, "drawer_enabled": ...}}`` when permitted."""
    user = getattr(request.state, "user", None)
    if user is None or is_token_principal(user):
        return {}
    try:
        resolved = await ensure_resolved_permissions(request)
        permissions = frozenset(str(p) for p in resolved)
    except Exception:
        fallback = getattr(request.state, "resolved_permissions", None) or ()
        permissions = frozenset(str(p) for p in fallback)
    if not grants(permissions, constants.PERM_USE):
        return {}
    settings = current_settings(getattr(request, "app", None))
    return {
        "chat": {
            "enabled": True,
            "drawer_enabled": settings.drawer_enabled,
        }
    }
