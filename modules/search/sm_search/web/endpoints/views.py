"""Inertia views for admin search index and public site search."""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from simple_module_core.access.permissions import grants
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse

from sm_search.contracts.registry import list_search_sources
from sm_search.core import constants
from sm_search.core.settings import current_settings
from sm_search.core.tenancy import bind_admin, bind_public

admin_router = APIRouter()
public_router = APIRouter()


@admin_router.get("/", response_model=None)
async def admin_search_view(
    request: Request,
    inertia: InertiaDep,
    q: str = Query(default="", max_length=constants.MAX_QUERY_LEN),
    _tenant_id: str = Depends(bind_admin),
) -> InertiaResponse:
    """Render the admin search index screen."""
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    perms = set(getattr(request.state, "resolved_permissions", None) or ())
    sources = list_search_sources(request.app)
    has_access = grants(perms, constants.PERM_VIEW) or any(
        any(grants(perms, rp) for rp in src.read_permissions) for src in sources
    )
    if not has_access:
        raise HTTPException(status_code=403, detail="Forbidden")

    settings = current_settings(request.app)
    return await inertia.render(
        constants._PAGE_ADMIN_INDEX,
        {
            "initialQuery": q,
            "canManage": grants(perms, constants.PERM_MANAGE),
            "semanticEnabled": settings.semantic_enabled,
            "indexingPaused": settings.indexing_paused,
            "sources": [{"id": s.id, "label": s.label, "label_key": s.label_key} for s in sources],
        },
    )


async def _render_public_search(
    request: Request,
    inertia: InertiaDep,
    q: str,
    locale: str,
) -> InertiaResponse:
    settings = current_settings(request.app)
    if not settings.public_enabled:
        raise HTTPException(status_code=404, detail=constants.NOT_FOUND_DETAIL)
    sources = list_search_sources(request.app)
    return await inertia.render(
        constants._PAGE_PUBLIC_INDEX,
        {
            "initialQuery": q,
            "locale": locale,
            "sources": [{"id": s.id, "label": s.label, "label_key": s.label_key} for s in sources],
        },
    )


@public_router.get("/", response_model=None)
async def public_search_view(
    request: Request,
    inertia: InertiaDep,
    q: str = Query(default="", max_length=constants.MAX_QUERY_LEN),
    locale: str = Query(default="", max_length=12),
    _tenant_id: str = Depends(bind_public),
) -> InertiaResponse:
    """Render the default-locale public site search page."""
    return await _render_public_search(request, inertia, q, locale)


_LOCALE_SEGMENT_RE = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")


def build_locale_public_router(prefix: str = constants.PUBLIC_VIEW_PREFIX) -> APIRouter:
    """Router for ``/{locale}<prefix>`` (default ``/{locale}/search``)."""
    clean_prefix = "/" + prefix.strip("/")
    loc_router = APIRouter()

    @loc_router.get(f"/{{locale}}{clean_prefix}", response_model=None)
    @loc_router.get(f"/{{locale}}{clean_prefix}/", response_model=None)
    async def public_search_locale_view(
        request: Request,
        locale: str,
        inertia: InertiaDep,
        q: str = Query(default="", max_length=constants.MAX_QUERY_LEN),
        _tenant_id: str = Depends(bind_public),
    ) -> InertiaResponse:
        if not _LOCALE_SEGMENT_RE.fullmatch(locale):
            raise HTTPException(status_code=404, detail=constants.NOT_FOUND_DETAIL)
        return await _render_public_search(request, inertia, q, locale)

    return loc_router
