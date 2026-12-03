"""AI SEO suggestion endpoint for pagebuilder (#392)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from simple_module_db import get_db
from sqlalchemy.ext.asyncio import AsyncSession

from pagebuilder.content.ai_seo import (
    SeoField,
    ai_request_dependency,
    resolve_content_locale,
    suggest_seo,
)
from pagebuilder.content.service.pages import PagesService
from pagebuilder.web.endpoints.api._deps import require_edit

router = APIRouter()


class SeoSuggestRequest(BaseModel):
    """Input for suggesting a page's SEO meta title or meta description."""

    field: SeoField
    page_id: int | None = None
    title: str | None = Field(default=None, max_length=300)
    locale: str | None = Field(default=None, max_length=16)
    draft_data: dict[str, Any] | None = None


class SeoSuggestResponse(BaseModel):
    """Suggested SEO text for the editor to review, edit, or discard."""

    suggestion: str
    field: SeoField
    locale: str
    model: str


@router.post(
    "/pages/suggest-seo",
    response_model=SeoSuggestResponse,
    dependencies=[require_edit],
)
async def suggest_page_seo(
    body: SeoSuggestRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    charge: Any = ai_request_dependency(),
) -> SeoSuggestResponse:
    """Suggest an SEO title or meta description from the draft body without saving."""
    response.headers["Cache-Control"] = "private, no-store"

    draft_data = body.draft_data
    title = body.title
    if body.page_id is not None:
        # Tenant-scoped read: 404 if the page belongs to another tenant or does not exist.
        page = await PagesService(db).get_page(body.page_id)
        if draft_data is None:
            draft_data = page.draft_data
        if title is None:
            title = page.title
        content_locale = resolve_content_locale(page.locale)
    else:
        content_locale = resolve_content_locale(body.locale)

    suggestion, model_name = await suggest_seo(
        field=body.field,
        draft_data=draft_data,
        title=title,
        locale=content_locale,
        charge=charge,
    )
    return SeoSuggestResponse(
        suggestion=suggestion,
        field=body.field,
        locale=content_locale,
        model=model_name,
    )
