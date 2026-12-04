"""Inertia shared props exposing public search route prefix to blocks and pages."""

from __future__ import annotations

from fastapi import Request

from sm_search.core.settings import current_settings


async def search_shared_props(request: Request) -> dict[str, dict[str, str]]:
    """Return ``{"search": {"public_route_prefix": ...}}`` for public & admin pages."""
    settings = current_settings(getattr(request, "app", None))
    return {
        "search": {
            "public_route_prefix": settings.public_route_prefix,
        }
    }
