"""AI-assisted alt-text suggestion endpoints for media assets.

Mounted under ``/api/pagebuilder`` with ``pagebuilder.edit`` + router-level
auth, tenant binding, and CSRF protection. Responses carry
``Cache-Control: private, no-store`` and never mutate ``MediaAsset.alt_text``.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response, status
from simple_module_db import current_tenant_id, get_db
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from pagebuilder.contracts.schemas import (
    BulkAltTextJobRead,
    BulkSuggestAltTextRequest,
    SuggestAltTextRequest,
    SuggestAltTextResponse,
)
from pagebuilder.core import tenancy
from pagebuilder.media import ai_alt_text, media_usage
from pagebuilder.media.ai_alt_text import (
    AI_NOT_CONFIGURED,
    ai_request_dependency,
    resolve_request_billing_subject,
    resolve_target_locale,
    suggest_for_asset,
)
from pagebuilder.media.ai_bulk_jobs import get_bulk_job, launch_bulk_suggest
from pagebuilder.media.media_service import MediaService
from pagebuilder.models import Page
from pagebuilder.web.deps import get_media_service
from pagebuilder.web.endpoints.api._deps import require_edit

router = APIRouter(dependencies=[require_edit])

_NO_STORE = "private, no-store"


def _active_tenant_id() -> str:
    return current_tenant_id.get() or tenancy.DEFAULT_TENANT


async def _page_locales_for_asset(
    db: AsyncSession,
    media: MediaService,
    asset_id: int,
) -> list[str]:
    asset = await media.get_asset(asset_id)
    read = media.to_read(asset)
    urls = [read.url, media.legacy_url_for(read.filename)]
    usages, _ = await media_usage.find(db, urls, limit=20)
    page_ids = [u.page_id for u in usages]
    if not page_ids:
        return []
    rows = await db.execute(select(Page.locale).where(col(Page.id).in_(page_ids)))
    return [loc for loc in rows.scalars().all() if loc]


@router.post(
    "/uploads/suggest-alt-text/bulk",
    response_model=BulkAltTextJobRead,
)
async def start_bulk_suggest_alt_text(
    request: Request,
    response: Response,
    body: BulkSuggestAltTextRequest = Body(default_factory=BulkSuggestAltTextRequest),
    db: AsyncSession = Depends(get_db),
    media: MediaService = Depends(get_media_service),
) -> BulkAltTextJobRead:
    """Start a background job suggesting alt text for images with empty alt text."""
    response.headers["Cache-Control"] = _NO_STORE
    if not ai_alt_text.is_ai_installed():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AI_NOT_CONFIGURED,
        )

    locale = resolve_target_locale(body.locale)
    folder_filter: str | None = None
    unfiled_only = False
    if body.folder is not None:
        trimmed = body.folder.strip().strip("/")
        if trimmed:
            folder_filter = trimmed
        else:
            unfiled_only = True

    tenant_id = _active_tenant_id()
    billing_subject = resolve_request_billing_subject(request, fallback=tenant_id)
    session_factory = request.app.state.sm.db.session_factory
    return await launch_bulk_suggest(
        session_factory=session_factory,
        db=db,
        tenant_id=tenant_id,
        billing_subject=billing_subject,
        locale=locale,
        media_root=media.storage_root,
        media_url_prefix=media.settings.media_url_prefix,
        folder=folder_filter,
        unfiled_only=unfiled_only,
        limit=body.limit,
    )


@router.get(
    "/uploads/suggest-alt-text/bulk/{job_id}",
    response_model=BulkAltTextJobRead,
)
async def get_bulk_suggest_alt_text(
    job_id: str,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> BulkAltTextJobRead:
    """Read status and reviewable suggestions for a tenant's bulk alt-text job."""
    response.headers["Cache-Control"] = _NO_STORE
    job = await get_bulk_job(db, job_id=job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bulk job not found")
    return job


@router.post(
    "/uploads/{asset_id}/suggest-alt-text",
    response_model=SuggestAltTextResponse,
)
async def suggest_asset_alt_text(
    asset_id: int,
    response: Response,
    body: SuggestAltTextRequest = Body(default_factory=SuggestAltTextRequest),
    charge: object = ai_request_dependency(),
    db: AsyncSession = Depends(get_db),
    media: MediaService = Depends(get_media_service),
) -> SuggestAltTextResponse:
    """Suggest alt text for one media asset without saving it."""
    response.headers["Cache-Control"] = _NO_STORE
    asset = await media.get_asset(asset_id)
    page_locales = (
        []
        if (body.locale and body.locale.strip())
        else await _page_locales_for_asset(db, media, asset_id)
    )
    locale = resolve_target_locale(body.locale, page_locales=page_locales)
    alt_text, model_name = await suggest_for_asset(
        asset,
        media_root=media.storage_root,
        locale=locale,
        request_charge=charge,
    )
    return SuggestAltTextResponse(alt_text=alt_text, locale=locale, model_name=model_name)
