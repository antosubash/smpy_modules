"""One asset: read it with its usage, describe it, or delete it.

Split from ``uploads.py`` because it answers a different question. That module
is about getting bytes in and out; this one is about what an asset *means* and
who depends on it.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse
from simple_module_db import current_tenant_id, get_db
from sqlalchemy.ext.asyncio import AsyncSession

from pagebuilder.content.snapshots.access import SectionAccess
from pagebuilder.contracts.schemas import (
    ExternalMediaUsage,
    MediaAssetDetail,
    MediaAssetRead,
    MediaAssetUpdate,
    MediaUsage,
)
from pagebuilder.core import tenancy
from pagebuilder.media import media_usage
from pagebuilder.media.media_service import MediaService
from pagebuilder.media.usage_registry import MediaUsageRegistry
from pagebuilder.web.deps import get_media_service
from pagebuilder.web.endpoints.api._deps import require_edit

router = APIRouter(dependencies=[require_edit])

#: References listed on the detail screen and 409 conflict payload before truncating.
_USAGE_LIMIT = 20


def _urls(media: MediaService, read: MediaAssetRead) -> list[str]:
    """Every URL a page or sibling module may reference this asset by: today's
    and the flat one stored before per-tenant media (#38), which is still served."""
    return [read.url, media.legacy_url_for(read.filename)]


def _usage_registry(request: Request) -> MediaUsageRegistry | None:
    services = getattr(request.app.state, "pagebuilder", None)
    registry = getattr(services, "media_usage_checkers", None)
    return registry if isinstance(registry, MediaUsageRegistry) else None


def _active_tenant_id() -> str:
    return current_tenant_id.get() or tenancy.DEFAULT_TENANT


async def _load(media: MediaService, asset_id: int):
    """``get_asset`` already raises 404 for a missing id — kept as one call site
    so the three handlers cannot drift on what "missing" means."""
    return await media.get_asset(asset_id)


async def _collect_usages(
    request: Request,
    db: AsyncSession,
    media: MediaService,
    read: MediaAssetRead,
) -> tuple[list[MediaUsage], int, list[ExternalMediaUsage], int]:
    urls = _urls(media, read)
    page_rows, page_total = await media_usage.find(db, urls, limit=_USAGE_LIMIT)
    access = await SectionAccess.for_request(request)
    ext_rows, ext_total = await media_usage.find_external(
        db,
        urls,
        registry=_usage_registry(request),
        tenant_id=_active_tenant_id(),
        limit=_USAGE_LIMIT,
        permissions=access.permissions,
    )
    pages = [MediaUsage(**vars(u)) for u in page_rows]
    external = [ExternalMediaUsage(**vars(r)) for r in ext_rows]
    return pages, page_total, external, ext_total


@router.get("/uploads/{asset_id}", response_model=MediaAssetDetail)
async def get_upload(
    asset_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    media: MediaService = Depends(get_media_service),
) -> MediaAssetDetail:
    asset = await _load(media, asset_id)
    read = media.to_read(asset)
    pages, page_total, external, ext_total = await _collect_usages(request, db, media, read)
    return MediaAssetDetail(
        asset=read,
        used_in=pages,
        used_in_total=page_total,
        external_usages=external,
        external_usages_total=ext_total,
    )


@router.put("/uploads/{asset_id}", response_model=MediaAssetDetail)
async def update_upload(
    asset_id: int,
    body: MediaAssetUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    media: MediaService = Depends(get_media_service),
) -> MediaAssetDetail:
    """Describe the asset. Editing alt text updates the starting value for future
    placements while existing blocks keep their own alt text."""
    asset = await _load(media, asset_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(asset, field, value)
    db.add(asset)
    await db.flush()
    await db.refresh(asset)

    read = media.to_read(asset)
    pages, page_total, external, ext_total = await _collect_usages(request, db, media, read)
    return MediaAssetDetail(
        asset=read,
        used_in=pages,
        used_in_total=page_total,
        external_usages=external,
        external_usages_total=ext_total,
    )


@router.delete(
    "/uploads/{asset_id}/checked",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_if_unused(
    asset_id: int,
    request: Request,
    force: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    media: MediaService = Depends(get_media_service),
) -> Response:
    """Delete, but refuse while the asset is still referenced by a page or sibling module.

    Deleting an asset in use fails silently in the worst way: the row goes, the
    file goes, and the pages or articles referencing it start serving a broken
    image that nobody notices. The 409 names every dependent page and external
    reference so the refusal is actionable; passing ``force=true`` overrides it.
    """
    asset = await _load(media, asset_id)
    if not force:
        read = media.to_read(asset)
        pages, page_total, external, ext_total = await _collect_usages(request, db, media, read)
        combined_total = page_total + ext_total
        if combined_total:
            titles = [u.title for u in pages] + [r.title for r in external]
            subject = f"{page_total} page(s)" if ext_total == 0 else f"{combined_total} place(s)"
            if titles:
                shown = titles[:3]
                where = ", ".join(shown)
                remaining = combined_total - len(shown)
                more = f" and {remaining} more" if remaining > 0 else ""
                detail_msg = f"Still used on {subject}: {where}{more}. Detach it there first."
            else:
                detail_msg = f"Still used on {subject}. Detach it there first."
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={
                    "detail": detail_msg,
                    "code": "media_in_use",
                    "pages": [u.model_dump() for u in pages],
                    "pages_total": page_total,
                    "external_references": [r.model_dump() for r in external],
                    "external_references_total": ext_total,
                },
            )
    await media.delete(asset_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
