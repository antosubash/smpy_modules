"""Tests for indexing, outbox coalescing, pause/resume, flush, and CLI helpers."""

from __future__ import annotations

from sm_search.cli import build_parser, format_status, run_flush, run_import, run_status
from sm_search.contracts import enqueue_delete, enqueue_reindex_source, enqueue_upsert
from sm_search.core.settings import SearchSettings
from sm_search.core.tenancy import tenant_scope
from sm_search.indexing.service import (
    delete_document,
    drain_outbox,
    flush_index,
    get_index_status,
    reindex_source,
    upsert_documents,
)
from sm_search.models.document import SearchDocumentRow
from sm_search.models.outbox import SearchOutboxRow
from sqlalchemy import select
from sqlmodel import col

from tests.conftest import make_doc, make_memory_source


async def test_upsert_update_delete_and_flush(db_session) -> None:
    d1 = make_doc(doc_id="1", title="First Title", body="Alpha content")
    d2 = make_doc(doc_id="2", title="Second Title", body="Beta content")
    assert await upsert_documents(db_session, "default", [d1, d2]) == 2

    # Updating the same (tenant, source, doc_id, locale) preserves hash on no-op.
    d1_same = make_doc(doc_id="1", title="First Title", body="Alpha content")
    await upsert_documents(db_session, "default", [d1_same])
    with tenant_scope("default"):
        rows = list((await db_session.execute(select(SearchDocumentRow))).scalars())
    assert len(rows) == 2
    first_hash = next(r.content_hash for r in rows if r.doc_id == "1")

    d1_edited = make_doc(doc_id="1", title="First Title Updated", body="Alpha content")
    await upsert_documents(db_session, "default", [d1_edited])
    with tenant_scope("default"):
        updated_row = (
            await db_session.execute(
                select(SearchDocumentRow).where(col(SearchDocumentRow.doc_id) == "1")
            )
        ).scalar_one()
    assert updated_row.content_hash != first_hash
    assert updated_row.title == "First Title Updated"

    assert await delete_document(db_session, "default", "articles", "1") == 1
    assert await flush_index(db_session, "default") == 1
    with tenant_scope("default"):
        remaining = list((await db_session.execute(select(SearchDocumentRow))).scalars())
    assert remaining == []


async def test_reindex_prunes_stale_documents(db_session) -> None:
    store = {"default": [make_doc(doc_id="1"), make_doc(doc_id="2")]}
    src = make_memory_source("articles", store)
    assert await reindex_source(db_session, "default", src) == 2

    # Remove doc 2 from source and reindex -> doc 2 pruned.
    store["default"] = [make_doc(doc_id="1", title="Kept")]
    assert await reindex_source(db_session, "default", src) == 1
    with tenant_scope("default"):
        ids = list((await db_session.execute(select(col(SearchDocumentRow.doc_id)))).scalars())
    assert ids == ["1"]


async def test_outbox_coalescing_and_pause_resume(db_session) -> None:
    store = {"default": [make_doc(doc_id="10", title="Coalesced Doc")]}
    src = make_memory_source("articles", store)
    sources = {"articles": src}

    # Queue rapid duplicate upserts for doc 10 and an upsert + delete for doc 11.
    await enqueue_upsert(db_session, "default", "articles", "10")
    await enqueue_upsert(db_session, "default", "articles", "10")
    await enqueue_upsert(db_session, "default", "articles", "11")
    await enqueue_delete(db_session, "default", "articles", "11")
    await db_session.flush()

    # When paused, drain does nothing.
    paused_cfg = SearchSettings(indexing_paused=True)
    paused_res = await drain_outbox(db_session, sources, settings=paused_cfg)
    assert paused_res["paused"] == 1
    assert paused_res["processed"] == 0

    # When resumed, coalesces 4 rows into 2 operations (2 coalesced).
    active_cfg = SearchSettings(indexing_paused=False)
    res = await drain_outbox(db_session, sources, settings=active_cfg)
    assert res == {"paused": 0, "processed": 2, "failed": 0, "coalesced": 2}

    with tenant_scope("default"):
        docs = list((await db_session.execute(select(SearchDocumentRow))).scalars())
        outbox = list((await db_session.execute(select(SearchOutboxRow))).scalars())
    assert [d.doc_id for d in docs] == ["10"]
    assert outbox == []

    # Reindex subsumes doc-level ops for the same source.
    await enqueue_upsert(db_session, "default", "articles", "10")
    await enqueue_reindex_source(db_session, "default", "articles")
    res2 = await drain_outbox(db_session, sources, settings=active_cfg)
    assert res2 == {"paused": 0, "processed": 1, "failed": 0, "coalesced": 1}


async def test_cli_helpers_and_status(db_session) -> None:
    src = make_memory_source(
        "articles", {"default": [make_doc(doc_id="1"), make_doc(doc_id="2", is_published=False)]}
    )
    counts = await run_import(db_session, [src], tenant_id="default")
    assert counts == {"articles": 2}

    status = await run_status(db_session, [src], tenant_id="default")
    assert status.total_documents == 2
    assert status.public_documents == 1
    formatted = format_status(status)
    assert "Documents: 2 total (1 public)" in formatted

    deleted = await run_flush(db_session, tenant_id="default", source_id="articles")
    assert deleted == 2

    status_after = await get_index_status(db_session, "default", [src])
    assert status_after.total_documents == 0

    parser = build_parser()
    parsed = parser.parse_args(["import", "--source", "articles", "--embeddings"])
    assert parsed.command == "import"
    assert parsed.source_id == "articles"
    assert parsed.embeddings is True
