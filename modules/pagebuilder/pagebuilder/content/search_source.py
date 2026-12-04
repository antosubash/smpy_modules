"""Optional ``simple_module_search`` source for PageBuilder pages.

Soft-optional: imports from ``sm_search.contracts`` only inside helpers so
PageBuilder boots and serves normally when ``simple_module_search`` is absent.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from pagebuilder.content.ai_seo import extract_draft_prose
from pagebuilder.core import locales
from pagebuilder.core.permissions import PERM_APPROVE, PERM_EDIT, PERM_PUBLISH
from pagebuilder.core.tenancy import tenant_scope
from pagebuilder.models import NOT_TRASHED, Page, PageStatus

if TYPE_CHECKING:
    from sm_search.contracts import SearchDocument, SearchSource

SOURCE_ID = "pages"
SOURCE_LABEL = "Pages"
SOURCE_LABEL_KEY = "pagebuilder.menu.pages"


def _page_public_url(page: Page) -> str:
    prefix = locales._settings().public_route_prefix
    return locales.public_path(prefix, page.slug, page.locale)


def page_to_document(page: Page) -> SearchDocument:
    """Convert a non-template, non-trashed :class:`Page` into a :class:`SearchDocument`."""
    from sm_search.contracts import SearchDocument

    is_published = (
        page.status == PageStatus.PUBLISHED
        and page.deleted_at is None
        and not page.is_template
    )
    is_public = is_published and bool(page.index_in_search)
    body_source: dict[str, Any] | None = (
        page.published_data if is_published and page.published_data is not None else page.draft_data
    )
    body = extract_draft_prose(body_source)
    summary = (page.meta_description or "").strip()
    return SearchDocument(
        source_id=SOURCE_ID,
        doc_id=str(page.id),
        tenant_id=page.tenant_id or "",
        locale=page.locale or "",
        title=(page.title or "").strip(),
        summary=summary,
        body=body,
        url=_page_public_url(page) if is_public else "",
        admin_url=f"/pagebuilder/{page.id}/edit",
        visibility="public" if is_public else "internal",
        is_published=is_published,
        index_in_search=bool(page.index_in_search),
        facets={
            "status": page.status.value,
            "locale": page.locale or "",
            "slug": page.slug,
        },
        sort_date=page.updated_at or page.created_at,
        embeddable=is_public,
    )


async def iter_page_documents(db: AsyncSession, tenant_id: str) -> AsyncIterator[SearchDocument]:
    """Stream all non-template, non-trashed pages for ``tenant_id``."""
    stmt = (
        select(Page)
        .where(
            NOT_TRASHED,
            col(Page.is_template).is_(False),
            col(Page.tenant_id) == tenant_id,
        )
        .order_by(col(Page.id).asc())
    )
    with tenant_scope(tenant_id):
        rows = list((await db.execute(stmt)).scalars().all())
    for page in rows:
        if page.id is not None:
            yield page_to_document(page)


async def get_page_documents(
    db: AsyncSession, tenant_id: str, doc_id: str
) -> list[SearchDocument]:
    """Return the current :class:`SearchDocument` for ``doc_id`` or ``[]`` if absent/trashed."""
    try:
        pid = int(doc_id)
    except ValueError:
        return []
    stmt = select(Page).where(
        col(Page.id) == pid,
        NOT_TRASHED,
        col(Page.is_template).is_(False),
        col(Page.tenant_id) == tenant_id,
    )
    with tenant_scope(tenant_id):
        page = (await db.execute(stmt)).scalars().first()
    if page is None or page.id is None:
        return []
    return [page_to_document(page)]


def build_search_source() -> SearchSource:
    """Build the PageBuilder :class:`SearchSource` descriptor."""
    from sm_search.contracts import SearchSource

    perms = (PERM_EDIT, PERM_PUBLISH, PERM_APPROVE)
    return SearchSource(
        id=SOURCE_ID,
        label=SOURCE_LABEL,
        label_key=SOURCE_LABEL_KEY,
        searchable_fields=("title", "summary", "body"),
        filterable_fields=("status", "locale"),
        sortable_fields=("relevance", "sort_date", "title"),
        read_permissions=perms,
        draft_permissions=perms,
        iter_documents=iter_page_documents,
        get_document=get_page_documents,
    )


def register_search_source_if_installed(app: FastAPI) -> None:
    """Register the PageBuilder search source when ``simple_module_search`` is installed."""
    try:
        from sm_search.contracts import register_search_source
    except ImportError:
        return
    register_search_source(app, build_search_source(), replace=True)


async def enqueue_page_upsert(db: AsyncSession, page: Page) -> None:
    """Queue a search outbox upsert (or delete if templated/trashed) when search is installed."""
    if page.id is None or not page.tenant_id:
        return
    try:
        from sm_search.contracts import enqueue_delete, enqueue_upsert
    except ImportError:
        return
    if page.is_template or page.deleted_at is not None:
        await enqueue_delete(db, page.tenant_id, SOURCE_ID, str(page.id))
    else:
        await enqueue_upsert(db, page.tenant_id, SOURCE_ID, str(page.id))


async def enqueue_page_delete(db: AsyncSession, tenant_id: str, page_id: int) -> None:
    """Queue a search outbox delete when ``simple_module_search`` is installed."""
    try:
        from sm_search.contracts import enqueue_delete
    except ImportError:
        return
    await enqueue_delete(db, tenant_id, SOURCE_ID, str(page_id))
