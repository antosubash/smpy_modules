"""AI-assisted article draft translation job trigger and polling endpoints (#393)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel
from simple_module_db import current_tenant_id, get_db
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from news.content.articles import ArticlesService
from news.content.translation.chunking import chunk_entries
from news.content.translation.extract import extract_article_draft
from news.content.translation.launch import (
    ai_chat_ready,
    ai_installed,
    launch,
    resolve_billing_subject,
)
from news.core.tenancy import DEFAULT_TENANT
from news.models import NOT_TRASHED, ArticleStatus, ArticleTranslationJob, NewsArticle
from news.web.endpoints.api._deps import require_edit

router = APIRouter(dependencies=[require_edit])

_NO_STORE = "private, no-store"


class TranslateArticleDraftRequest(BaseModel):
    """Optional parameters when starting an AI article draft translation job."""

    source_article_id: int | None = None
    expected_updated_at: datetime | None = None


class ArticleTranslationJobRead(BaseModel):
    """Public status view of an article draft translation job."""

    id: int
    article_id: int
    source_article_id: int | None = None
    source_locale: str | None = None
    target_locale: str
    status: str
    total_chunks: int
    completed_chunks: int
    error_code: str | None = None
    error_detail: str | None = None
    model_name: str | None = None


def _to_read(job: ArticleTranslationJob) -> ArticleTranslationJobRead:
    return ArticleTranslationJobRead(
        id=job.id or 0,
        article_id=job.article_id,
        source_article_id=job.source_article_id,
        source_locale=job.source_locale,
        target_locale=job.target_locale,
        status=job.status,
        total_chunks=job.total_chunks,
        completed_chunks=job.completed_chunks,
        error_code=job.error_code,
        error_detail=job.error_detail,
        model_name=job.model_name,
    )


async def _resolve_source_article(
    db: AsyncSession,
    target: NewsArticle,
    source_article_id: int | None,
) -> tuple[NewsArticle, str | None]:
    """Choose the content source article and inferred source locale."""
    if source_article_id is not None:
        source = await ArticlesService(db).get_article(source_article_id)
        if source.translation_group != target.translation_group:
            raise HTTPException(
                status_code=422,
                detail="Source article is not in the same translation group.",
            )
        return source, source.locale

    siblings_res = await db.execute(
        select(NewsArticle)
        .where(
            NOT_TRASHED,
            NewsArticle.translation_group == target.translation_group,
            NewsArticle.id != target.id,
        )
        .order_by(NewsArticle.id)
    )
    siblings = list(siblings_res.scalars().all())
    inferred_locale = siblings[0].locale if siblings else None

    target_blocks = (target.draft_data or {}).get("content")
    if target_blocks:
        return target, inferred_locale
    for sibling in siblings:
        if (sibling.draft_data or {}).get("content"):
            return sibling, sibling.locale
    return target, inferred_locale


@router.post(
    "/articles/{article_id}/translate-draft",
    response_model=ArticleTranslationJobRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_translate_article_draft(
    article_id: int,
    request: Request,
    response: Response,
    body: TranslateArticleDraftRequest | None = None,
    db: AsyncSession = Depends(get_db),
) -> ArticleTranslationJobRead:
    """Start a background AI translation job writing into ``article_id``'s draft."""
    response.headers["Cache-Control"] = _NO_STORE
    if not ai_installed() or not ai_chat_ready():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ai_not_configured",
        )

    target = await ArticlesService(db).get_article(article_id)
    if target.status != ArticleStatus.DRAFT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "published_target"
                if target.status == ArticleStatus.PUBLISHED
                else "non_draft_target"
            ),
        )
    payload = body or TranslateArticleDraftRequest()
    source, source_locale = await _resolve_source_article(db, target, payload.source_article_id)

    base_snapshot: dict[str, Any] = {
        "title": source.title,
        "meta_description": source.meta_description,
        "draft_data": deepcopy(source.draft_data or {}),
    }
    extracted = extract_article_draft(
        title=source.title,
        meta_description=source.meta_description,
        draft_data=source.draft_data,
    )

    tenant_id = current_tenant_id.get() or DEFAULT_TENANT
    billing_subject = resolve_billing_subject(request, tenant_id)
    expected_at = (
        payload.expected_updated_at
        if "expected_updated_at" in payload.model_fields_set
        else target.updated_at
    )

    job = ArticleTranslationJob(
        article_id=target.id or article_id,
        source_article_id=source.id if source.id != target.id else None,
        source_locale=source_locale,
        target_locale=target.locale,
        billing_subject=billing_subject,
        expected_updated_at=expected_at,
        status="pending",
        base_snapshot=base_snapshot,
    )
    db.add(job)
    await db.flush()
    assert job.id is not None

    chunks = chunk_entries(extracted.strings, extracted.paths, job_id=job.id)
    job.chunks_payload = chunks
    job.total_chunks = len(chunks)
    db.add(job)
    await db.commit()
    job_id = job.id

    await launch(request.app, tenant_id=tenant_id, job_id=job_id)

    refreshed = await db.get(ArticleTranslationJob, job_id, populate_existing=True)
    if refreshed is None:  # pragma: no cover - row was just committed
        raise HTTPException(status_code=404, detail="Translation job not found")
    return _to_read(refreshed)


@router.get(
    "/articles/{article_id}/translation-jobs/{job_id}",
    response_model=ArticleTranslationJobRead,
)
async def get_article_translation_job(
    article_id: int,
    job_id: int,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> ArticleTranslationJobRead:
    """Poll the status of an article draft translation job (tenant-scoped)."""
    response.headers["Cache-Control"] = _NO_STORE
    res = await db.execute(
        select(ArticleTranslationJob).where(
            ArticleTranslationJob.id == job_id,
            ArticleTranslationJob.article_id == article_id,
        )
    )
    job = res.scalars().first()
    if job is None:
        raise HTTPException(status_code=404, detail="Translation job not found")
    return _to_read(job)
