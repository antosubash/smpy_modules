"""AI SEO title, meta description, and excerpt suggestion endpoint for news (#392)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from simple_module_db import get_db
from sqlalchemy.ext.asyncio import AsyncSession

from news.content import service
from news.core.constants import MAX_TITLE_LEN, PRIVATE_CACHE_CONTROL
from news.core.errors import ArticleNotFound
from news.integrations.ai_seo import (
    NewsSeoField,
    ai_request_dependency,
    resolve_article_locale,
    suggest_article_seo,
)
from news.web.endpoints.api._deps import require_edit

router = APIRouter()


class ArticleSeoSuggestRequest(BaseModel):
    """Input for suggesting an article's SEO title, meta description, or excerpt."""

    field: NewsSeoField
    title: str | None = Field(default=None, max_length=MAX_TITLE_LEN)
    draft_data: dict[str, Any] | None = None


class ArticleSeoSuggestResponse(BaseModel):
    """Suggested text for the editor to review, edit, or discard."""

    suggestion: str
    field: NewsSeoField
    locale: str
    model: str


@router.post(
    "/articles/{article_id}/suggest-seo",
    response_model=ArticleSeoSuggestResponse,
    dependencies=[require_edit],
)
async def suggest_seo_for_article(
    article_id: int,
    body: ArticleSeoSuggestRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    charge: Any = ai_request_dependency(),
) -> ArticleSeoSuggestResponse:
    """Suggest an SEO title, meta description, or excerpt from the draft body without saving."""
    response.headers["Cache-Control"] = PRIVATE_CACHE_CONTROL

    # Tenant-scoped read: 404 if the article belongs to another tenant or does not exist.
    article = await service.get(db, article_id)
    if article is None:
        raise ArticleNotFound

    draft_data = body.draft_data if body.draft_data is not None else article.draft_data
    title = body.title if body.title is not None else article.title
    content_locale = resolve_article_locale(article.locale)

    suggestion, model_name = await suggest_article_seo(
        field=body.field,
        draft_data=draft_data,
        title=title,
        locale=content_locale,
        charge=charge,
    )
    return ArticleSeoSuggestResponse(
        suggestion=suggestion,
        field=body.field,
        locale=content_locale,
        model=model_name,
    )
