"""Optional ``simple_module_search`` source for News articles.

Soft-optional: imports from ``sm_search.contracts`` only inside helpers so
News boots and serves normally when ``simple_module_search`` is absent.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from news.core import constants
from news.core.settings import public_article_path
from news.core.tenancy import tenant_scope
from news.integrations.ai_seo import extract_draft_prose
from news.models import NOT_TRASHED, ArticleStatus, NewsArticle, NewsArticleTag, NewsTag

if TYPE_CHECKING:
    from sm_search.contracts import SearchDocument, SearchSource

SOURCE_ID = "articles"
SOURCE_LABEL = constants.MENU_LABEL_ARTICLES
SOURCE_LABEL_KEY = constants.MENU_LABEL_KEY_ARTICLES


async def _tags_by_article(
    db: AsyncSession, tenant_id: str, article_ids: Sequence[int]
) -> dict[int, list[str]]:
    if not article_ids:
        return {}
    stmt = (
        select(col(NewsArticleTag.article_id), col(NewsTag.name))
        .join(NewsTag, col(NewsTag.id) == col(NewsArticleTag.tag_id))
        .where(
            col(NewsArticleTag.article_id).in_(list(article_ids)),
            col(NewsTag.tenant_id) == tenant_id,
        )
        .order_by(col(NewsTag.name).asc())
    )
    rows = (await db.execute(stmt)).all()
    grouped: dict[int, list[str]] = {}
    for aid, name in rows:
        grouped.setdefault(int(aid), []).append(str(name))
    return grouped


def article_to_document(
    article: NewsArticle, tags: Sequence[str] = ()
) -> SearchDocument:
    """Convert a non-trashed :class:`NewsArticle` into a :class:`SearchDocument`."""
    from sm_search.contracts import SearchDocument

    is_published = (
        article.status == ArticleStatus.PUBLISHED
        and article.published_data is not None
        and article.deleted_at is None
    )
    is_public = is_published and bool(article.index_in_search)
    body_source: dict[str, Any] | None = (
        article.published_data if is_published else article.draft_data
    )
    parts: list[str] = []
    prose = extract_draft_prose(body_source)
    if prose:
        parts.append(prose)
    if article.category and article.category.strip():
        parts.append(article.category.strip())
    tag_list = [t.strip() for t in tags if t and t.strip()]
    if tag_list:
        parts.append(" ".join(tag_list))
    body = "\n".join(parts).strip()

    facets: dict[str, str | list[str]] = {
        "category": (article.category or "").strip(),
        "tags": tag_list,
        "status": article.status.value,
        "locale": article.locale or "",
    }
    return SearchDocument(
        source_id=SOURCE_ID,
        doc_id=str(article.id),
        tenant_id=article.tenant_id or "",
        locale=article.locale or "",
        title=(article.title or "").strip(),
        summary=(article.meta_description or "").strip(),
        body=body,
        url=public_article_path(article.slug, article.locale) if is_public else "",
        admin_url=constants.ARTICLE_EDITOR_URL.format(article_id=article.id),
        visibility="public" if is_public else "internal",
        is_published=is_published,
        index_in_search=bool(article.index_in_search),
        facets=facets,
        sort_date=article.published_at or article.updated_at or article.created_at,
        embeddable=is_public,
    )


async def iter_article_documents(
    db: AsyncSession, tenant_id: str
) -> AsyncIterator[SearchDocument]:
    """Stream all non-trashed articles for ``tenant_id``."""
    stmt = (
        select(NewsArticle)
        .where(NOT_TRASHED, col(NewsArticle.tenant_id) == tenant_id)
        .order_by(col(NewsArticle.id).asc())
    )
    with tenant_scope(tenant_id):
        rows = list((await db.execute(stmt)).scalars().all())
        ids = [a.id for a in rows if a.id is not None]
        tag_map = await _tags_by_article(db, tenant_id, ids)
    for article in rows:
        if article.id is not None:
            yield article_to_document(article, tag_map.get(article.id, ()))


async def get_article_documents(
    db: AsyncSession, tenant_id: str, doc_id: str
) -> list[SearchDocument]:
    """Return the current :class:`SearchDocument` for ``doc_id`` or ``[]`` if absent/trashed."""
    try:
        aid = int(doc_id)
    except ValueError:
        return []
    stmt = select(NewsArticle).where(
        col(NewsArticle.id) == aid,
        NOT_TRASHED,
        col(NewsArticle.tenant_id) == tenant_id,
    )
    with tenant_scope(tenant_id):
        article = (await db.execute(stmt)).scalars().first()
        if article is None or article.id is None:
            return []
        tag_map = await _tags_by_article(db, tenant_id, [article.id])
    return [article_to_document(article, tag_map.get(article.id, ()))]


def build_search_source() -> SearchSource:
    """Build the News :class:`SearchSource` descriptor."""
    from sm_search.contracts import SearchSource

    return SearchSource(
        id=SOURCE_ID,
        label=SOURCE_LABEL,
        label_key=SOURCE_LABEL_KEY,
        searchable_fields=("title", "summary", "body"),
        filterable_fields=("category", "tags", "status", "locale"),
        sortable_fields=("relevance", "sort_date", "title"),
        read_permissions=(constants.PERM_VIEW, constants.PERM_EDIT),
        draft_permissions=(constants.PERM_EDIT,),
        iter_documents=iter_article_documents,
        get_document=get_article_documents,
    )


def register_search_source_if_installed(app: FastAPI) -> None:
    """Register the News search source when ``simple_module_search`` is installed."""
    try:
        from sm_search.contracts import register_search_source
    except ImportError:
        return
    register_search_source(app, build_search_source(), replace=True)


async def enqueue_article_upsert(db: AsyncSession, article: NewsArticle) -> None:
    """Queue a search outbox upsert (or delete if trashed) when search is installed."""
    if article.id is None or not article.tenant_id:
        return
    try:
        from sm_search.contracts import enqueue_delete, enqueue_upsert
    except ImportError:
        return
    if article.deleted_at is not None:
        await enqueue_delete(db, article.tenant_id, SOURCE_ID, str(article.id))
    else:
        await enqueue_upsert(db, article.tenant_id, SOURCE_ID, str(article.id))


async def enqueue_article_delete(
    db: AsyncSession, tenant_id: str, article_id: int
) -> None:
    """Queue a search outbox delete when ``simple_module_search`` is installed."""
    try:
        from sm_search.contracts import enqueue_delete
    except ImportError:
        return
    await enqueue_delete(db, tenant_id, SOURCE_ID, str(article_id))
