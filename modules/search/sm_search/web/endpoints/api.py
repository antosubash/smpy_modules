"""Search JSON API endpoints (admin, public, suggest, status, reindex, pause)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from simple_module_core.access.permissions import grants
from simple_module_db import get_db
from simple_module_hosting.auth.permissions import RequiresPermission
from sqlalchemy.ext.asyncio import AsyncSession

from sm_search.contracts.outbox import enqueue_reindex_source
from sm_search.contracts.registry import get_search_source, list_search_sources
from sm_search.contracts.types import IndexStatus, SearchResponse
from sm_search.core import constants
from sm_search.core.settings import current_settings, get_app_services, persist_indexing_paused
from sm_search.core.tenancy import bind_admin, bind_public
from sm_search.indexing.service import (
    drain_outbox,
    drain_outbox_if_eager,
    get_index_status,
    reindex_source,
)
from sm_search.query.engine import search_admin, search_public, suggest_public

router = APIRouter()


def _serialize_response(resp: SearchResponse) -> dict[str, Any]:
    return {
        "query": resp.query,
        "total": resp.total,
        "limit": resp.limit,
        "offset": resp.offset,
        "mode": resp.mode,
        "hits": [
            {
                "source_id": h.source_id,
                "doc_id": h.doc_id,
                "locale": h.locale,
                "title": h.title,
                "snippet": h.snippet,
                "url": h.url,
                "admin_url": h.admin_url,
                "visibility": h.visibility,
                "is_published": h.is_published,
                "score": h.score,
                "facets": dict(h.facets),
                "sort_date": h.sort_date.isoformat() if h.sort_date else None,
            }
            for h in resp.hits
        ],
        "facets": [
            {
                "source_id": f.source_id,
                "label": f.label,
                "label_key": f.label_key,
                "count": f.count,
            }
            for f in resp.facets
        ],
    }


def _serialize_status(st: IndexStatus) -> dict[str, Any]:
    return {
        "total_documents": st.total_documents,
        "public_documents": st.public_documents,
        "embedded_documents": st.embedded_documents,
        "pending_outbox": st.pending_outbox,
        "failed_outbox": st.failed_outbox,
        "indexing_paused": st.indexing_paused,
        "semantic_enabled": st.semantic_enabled,
        "sources": [
            {
                "source_id": f.source_id,
                "label": f.label,
                "label_key": f.label_key,
                "count": f.count,
            }
            for f in st.sources
        ],
    }


def _caller_permissions(request: Request) -> set[str]:
    perms = getattr(request.state, "resolved_permissions", None)
    if perms is None:
        return set()
    return set(perms)


class ReindexPayload(BaseModel):
    source_id: str | None = None
    immediate: bool = False
    with_embeddings: bool = False


class PausePayload(BaseModel):
    paused: bool


@router.get("/admin")
async def api_search_admin(
    request: Request,
    response: Response,
    q: str = Query(default="", max_length=constants.MAX_QUERY_LEN),
    source: list[str] | None = Query(default=None),
    locale: str | None = Query(default=None, max_length=12),
    status: str | None = Query(default=None, pattern="^(published|draft)$"),
    sort: str = Query(default="relevance", pattern="^(relevance|sort_date|title)$"),
    limit: int = Query(default=constants.DEFAULT_LIMIT, ge=1, le=constants.MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    tenant_id: str = Depends(bind_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Authenticated admin search across all sources the caller is permitted to read."""
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    perms = _caller_permissions(request)
    sources = list_search_sources(request.app)
    has_access = grants(perms, constants.PERM_VIEW) or any(
        any(grants(perms, rp) for rp in src.read_permissions) for src in sources
    )
    if not has_access:
        raise HTTPException(status_code=403, detail="Forbidden")

    response.headers["Cache-Control"] = constants.PRIVATE_CACHE_CONTROL
    settings = current_settings(request.app)
    await drain_outbox_if_eager(
        db, {s.id: s for s in sources}, tenant_id=tenant_id, settings=settings
    )
    result = await search_admin(
        db,
        tenant_id,
        q,
        sources,
        perms,
        user,
        locale=locale,
        status=status,
        source_ids=source,
        sort=sort,
        limit=limit,
        offset=offset,
        settings=settings,
    )
    return _serialize_response(result)


@router.get("/public")
async def api_search_public(
    request: Request,
    q: str = Query(default="", max_length=constants.MAX_QUERY_LEN),
    source: list[str] | None = Query(default=None),
    locale: str = Query(default="", max_length=12),
    limit: int = Query(default=constants.DEFAULT_LIMIT, ge=1, le=constants.MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    tenant_id: str = Depends(bind_public),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Anonymous public site search (tenant- and locale-scoped, public published docs only)."""
    settings = current_settings(request.app)
    if not settings.public_enabled:
        raise HTTPException(status_code=404, detail=constants.NOT_FOUND_DETAIL)
    sources = list_search_sources(request.app)
    await drain_outbox_if_eager(
        db, {s.id: s for s in sources}, tenant_id=tenant_id, settings=settings
    )
    result = await search_public(
        db,
        tenant_id,
        q,
        sources,
        locale=locale,
        source_ids=source,
        limit=limit,
        offset=offset,
        settings=settings,
    )
    return _serialize_response(result)


@router.get("/public/suggest")
async def api_search_public_suggest(
    request: Request,
    q: str = Query(default="", max_length=constants.MAX_QUERY_LEN),
    locale: str = Query(default="", max_length=12),
    limit: int = Query(
        default=constants.DEFAULT_SUGGEST_LIMIT, ge=1, le=constants.MAX_SUGGEST_LIMIT
    ),
    tenant_id: str = Depends(bind_public),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Anonymous prefix/keyword title suggestions from public published docs only."""
    settings = current_settings(request.app)
    if not settings.public_enabled:
        raise HTTPException(status_code=404, detail=constants.NOT_FOUND_DETAIL)
    sources = list_search_sources(request.app)
    await drain_outbox_if_eager(
        db, {s.id: s for s in sources}, tenant_id=tenant_id, settings=settings
    )
    items = await suggest_public(db, tenant_id, q, locale=locale, limit=limit)
    return {"query": q.strip(), "suggestions": items}


@router.get("/status", dependencies=[Depends(RequiresPermission(constants.PERM_MANAGE))])
async def api_search_status(
    request: Request,
    response: Response,
    tenant_id: str = Depends(bind_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return index document counts, outbox backlog, and pause/semantic flags."""
    response.headers["Cache-Control"] = constants.PRIVATE_CACHE_CONTROL
    settings = current_settings(request.app)
    status = await get_index_status(
        db, tenant_id, list_search_sources(request.app), settings=settings
    )
    return _serialize_status(status)


@router.post("/reindex", dependencies=[Depends(RequiresPermission(constants.PERM_MANAGE))])
async def api_search_reindex(
    request: Request,
    payload: ReindexPayload | None = None,
    tenant_id: str = Depends(bind_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Trigger a reindex of one or all registered search sources."""
    body = payload or ReindexPayload()
    settings = current_settings(request.app)
    if body.source_id is not None:
        source = get_search_source(request.app, body.source_id)
        if source is None:
            raise HTTPException(status_code=404, detail=f"Unknown search source: {body.source_id}")
        targets = (source,)
    else:
        targets = list_search_sources(request.app)

    if body.immediate:
        indexed: dict[str, int] = {}
        for src in targets:
            indexed[src.id] = await reindex_source(
                db,
                tenant_id,
                src,
                with_embeddings=body.with_embeddings or settings.semantic_enabled,
            )
        await db.commit()
        return {"status": "completed", "indexed": indexed}

    queued: list[str] = []
    for src in targets:
        await enqueue_reindex_source(db, tenant_id, src.id)
        queued.append(src.id)
    if not settings.indexing_paused:
        await drain_outbox(
            db,
            {s.id: s for s in targets},
            tenant_id=tenant_id,
            settings=settings,
        )
    await db.commit()
    return {"status": "queued", "sources": queued}


@router.post("/pause", dependencies=[Depends(RequiresPermission(constants.PERM_MANAGE))])
async def api_search_pause(
    request: Request,
    payload: PausePayload,
    _tenant_id: str = Depends(bind_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Pause or resume background outbox draining (persisted for Celery workers)."""
    services = get_app_services(request.app)
    services.settings.indexing_paused = payload.paused
    await persist_indexing_paused(db, payload.paused)
    await db.commit()
    return {"indexing_paused": services.settings.indexing_paused}
