"""Tests for PageBuilder's optional ``simple_module_search`` source."""

from __future__ import annotations

from fastapi import FastAPI
from pagebuilder.content.search_source import (
    SOURCE_ID,
    build_search_source,
    register_search_source_if_installed,
)
from pagebuilder.content.service.pages import PagesService
from pagebuilder.contracts.schemas import PageCreate, PageUpdate
from pagebuilder.module import PagebuilderModule
from sm_search.contracts import get_search_source
from sm_search.models import Base as SearchBase
from sm_search.models.outbox import SearchOutboxRow
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def _ensure_search_tables(db: AsyncSession) -> None:
    conn = await db.connection()
    await conn.run_sync(SearchBase.metadata.create_all)


def test_registration_is_idempotent() -> None:
    app = FastAPI()
    register_search_source_if_installed(app)
    PagebuilderModule().register_search_sources(app)

    src = get_search_source(app, SOURCE_ID)
    assert src is not None
    assert src.id == "pages"
    assert "pagebuilder.edit" in src.read_permissions
    assert "pagebuilder.publish" in src.read_permissions
    assert "pagebuilder.approve" in src.read_permissions


async def test_page_document_extraction_and_visibility(db: AsyncSession) -> None:
    svc = PagesService(db)
    pub = await svc.create(
        PageCreate(
            title="Public Guide",
            slug="public-guide",
            meta_description="Overview of the guide",
            draft_data={
                "root": {"props": {"title": "Public Guide"}},
                "content": [
                    {"type": "Heading", "props": {"id": "Heading-1", "text": "Published Body"}}
                ],
                "zones": {},
            },
        )
    )
    assert pub.id is not None
    await svc.publish(pub.id)
    # Edit draft after publishing: public search must keep published_data prose.
    await svc.update(
        pub.id,
        PageUpdate(
            draft_data={
                "root": {"props": {"title": "Public Guide"}},
                "content": [
                    {"type": "Heading", "props": {"id": "Heading-1", "text": "Unpublished Secret"}}
                ],
                "zones": {},
            }
        ),
    )

    draft = await svc.create(
        PageCreate(
            title="Work In Progress",
            slug="wip",
            draft_data={
                "root": {"props": {"title": "WIP"}},
                "content": [{"type": "Text", "props": {"id": "Text-1", "text": "Draft notes"}}],
                "zones": {},
            },
        )
    )
    noindex = await svc.create(
        PageCreate(
            title="Hidden Landing",
            slug="hidden-landing",
            index_in_search=False,
        )
    )
    assert noindex.id is not None
    await svc.publish(noindex.id)

    template = await svc.create(
        PageCreate(title="Starter Template", slug="starter-tpl", is_template=True)
    )
    trashed = await svc.create(PageCreate(title="Trashed Page", slug="trashed-page"))
    assert trashed.id is not None
    await svc.delete(trashed.id)

    src = build_search_source()
    docs = [doc async for doc in src.iter_documents(db, "default")]
    by_id = {d.doc_id: d for d in docs}

    assert str(pub.id) in by_id
    assert str(draft.id) in by_id
    assert str(noindex.id) in by_id
    assert str(template.id) not in by_id
    assert str(trashed.id) not in by_id

    pub_doc = by_id[str(pub.id)]
    assert pub_doc.visibility == "public"
    assert pub_doc.is_published is True
    assert pub_doc.embeddable is True
    assert pub_doc.url == "/p/public-guide"
    assert "Published Body" in pub_doc.body
    assert "Unpublished Secret" not in pub_doc.body
    assert "zones" not in pub_doc.body
    assert "Heading-1" not in pub_doc.body

    draft_doc = by_id[str(draft.id)]
    assert draft_doc.visibility == "internal"
    assert draft_doc.is_published is False
    assert draft_doc.embeddable is False
    assert draft_doc.url == ""
    assert "Draft notes" in draft_doc.body

    noindex_doc = by_id[str(noindex.id)]
    assert noindex_doc.visibility == "internal"
    assert noindex_doc.is_published is True
    assert noindex_doc.index_in_search is False
    assert noindex_doc.embeddable is False
    assert noindex_doc.url == ""

    assert await src.get_document(db, "default", str(trashed.id)) == []
    assert await src.get_document(db, "default", str(template.id)) == []
    assert await src.get_document(db, "default", "not-an-int") == []


async def test_pages_service_enqueues_outbox_events(db: AsyncSession) -> None:
    await _ensure_search_tables(db)
    svc = PagesService(db)
    page = await svc.create(PageCreate(title="Outbox Page", slug="outbox-page"))
    assert page.id is not None
    await svc.publish(page.id)
    await svc.delete(page.id)
    await svc.restore(page.id)
    await svc.delete(page.id)
    await svc.purge(page.id)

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
    actions = [r.action for r in rows if r.doc_id == str(page.id)]
    assert actions == ["upsert", "upsert", "delete", "upsert", "delete", "delete"]
