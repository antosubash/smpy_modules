"""Tests for News's optional ``simple_module_search`` source."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from news.content.articles import ArticlesService
from news.content.taxonomy import tag_service
from news.core import constants
from news.integrations.search_source import (
    SOURCE_ID,
    article_to_document,
    build_search_source,
    register_search_source_if_installed,
)
from news.models import NewsArticle
from news.module import NewsModule
from sm_search.contracts import get_search_source
from sm_search.models import Base as SearchBase
from sm_search.models.outbox import SearchOutboxRow
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.parametrize("date_field", ["published_at", "updated_at", "created_at"])
def test_article_document_normalizes_naive_sort_date(date_field: str) -> None:
    article = NewsArticle(id=10, title="SQLite article", slug="sqlite-article")
    article.published_at = article.updated_at = None
    setattr(article, date_field, datetime(2026, 1, 15, 12))
    doc = article_to_document(article)
    assert doc.sort_date == datetime(2026, 1, 15, 12, tzinfo=UTC)
    assert doc.sort_date.tzinfo is UTC


async def _ensure_search_tables(db: AsyncSession) -> None:
    conn = await db.connection()
    await conn.run_sync(SearchBase.metadata.create_all)


def test_registration_is_idempotent() -> None:
    app = FastAPI()
    register_search_source_if_installed(app)
    NewsModule().register_search_sources(app)

    src = get_search_source(app, SOURCE_ID)
    assert src is not None
    assert src.id == "articles"
    assert src.read_permissions == (constants.PERM_VIEW, constants.PERM_EDIT)
    assert src.draft_permissions == (constants.PERM_EDIT,)


async def test_article_document_extraction_tags_and_visibility(db: AsyncSession) -> None:
    svc = ArticlesService(db)
    pub = await svc.create(
        title="Climate Update",
        slug="climate-update",
        category="Research",
        draft_data={
            "root": {"props": {"title": "Climate Update"}},
            "content": [{"type": "Text", "props": {"id": "Text-1", "text": "Published findings"}}],
            "zones": {},
        },
    )
    assert pub.id is not None
    await svc.publish(pub.id)
    await tag_service.set_for_article(db, pub.id, ["Climate", "Policy"])
    # Draft edit after publish must not leak into public published_data body.
    await svc.save_body(
        pub.id,
        {
            "root": {"props": {"title": "Climate Update"}},
            "content": [{"type": "Text", "props": {"id": "Text-1", "text": "Secret draft edit"}}],
            "zones": {},
        },
    )

    draft = await svc.create(title="Draft Story", slug="draft-story", category="Internal")
    noindex = await svc.create(title="Noindex Story", slug="noindex-story")
    assert noindex.id is not None
    await svc.update(noindex.id, {"index_in_search": False})
    await svc.publish(noindex.id)

    trashed = await svc.create(title="Trashed Story", slug="trashed-story")
    assert trashed.id is not None
    await svc.trash(trashed.id)

    src = build_search_source()
    docs = [doc async for doc in src.iter_documents(db, "default")]
    by_id = {d.doc_id: d for d in docs}

    assert str(pub.id) in by_id
    assert str(draft.id) in by_id
    assert str(noindex.id) in by_id
    assert str(trashed.id) not in by_id

    pub_doc = by_id[str(pub.id)]
    assert pub_doc.visibility == "public"
    assert pub_doc.is_published is True
    assert pub_doc.embeddable is True
    assert pub_doc.url == "/news/climate-update"
    assert "Published findings" in pub_doc.body
    assert "Secret draft edit" not in pub_doc.body
    assert "Research" in pub_doc.body
    assert "Climate" in pub_doc.body
    assert "Policy" in pub_doc.body
    assert pub_doc.facets["category"] == "Research"
    assert pub_doc.facets["tags"] == ["Climate", "Policy"]

    draft_doc = by_id[str(draft.id)]
    assert draft_doc.visibility == "internal"
    assert draft_doc.is_published is False
    assert draft_doc.embeddable is False
    assert draft_doc.url == ""

    noindex_doc = by_id[str(noindex.id)]
    assert noindex_doc.visibility == "internal"
    assert noindex_doc.index_in_search is False
    assert noindex_doc.embeddable is False
    assert noindex_doc.url == ""

    assert await src.get_document(db, "default", str(trashed.id)) == []
    assert await src.get_document(db, "default", "invalid") == []


async def test_articles_service_enqueues_outbox_events(db: AsyncSession) -> None:
    await _ensure_search_tables(db)
    svc = ArticlesService(db)
    art = await svc.create(title="Outbox Article", slug="outbox-article")
    assert art.id is not None
    await svc.publish(art.id)
    await svc.trash(art.id)
    await svc.restore(art.id)
    await svc.purge(art.id)

    rows = list(
        (
            await db.execute(
                select(SearchOutboxRow)
                .where(SearchOutboxRow.source_id == SOURCE_ID)
                .order_by(SearchOutboxRow.id.asc())
            )
        )
        .scalars()
        .all()
    )
    actions = [r.action for r in rows if r.doc_id == str(art.id)]
    assert actions == ["upsert", "upsert", "delete", "upsert", "delete"]


async def test_restore_revision_enqueues_outbox(db: AsyncSession) -> None:
    """Finding #10: restore_revision enqueues a search outbox upsert."""
    await _ensure_search_tables(db)
    svc = ArticlesService(db)
    art = await svc.create(title="Revision Article", slug="rev-article")
    assert art.id is not None
    await svc.publish(art.id)
    revs = await svc.list_revisions(art.id)
    assert revs and revs[0].id is not None

    await svc.restore_revision(art.id, revs[0].id)
    rows = list(
        (
            await db.execute(
                select(SearchOutboxRow)
                .where(
                    SearchOutboxRow.source_id == SOURCE_ID,
                    SearchOutboxRow.doc_id == str(art.id),
                )
                .order_by(SearchOutboxRow.id.asc())
            )
        )
        .scalars()
        .all()
    )
    assert [r.action for r in rows] == ["upsert", "upsert", "upsert"]
