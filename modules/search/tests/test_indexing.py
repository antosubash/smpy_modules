"""Tests for indexing, outbox coalescing, pause/resume, flush, and CLI helpers."""

from __future__ import annotations

from datetime import UTC, datetime

from simple_module_db import init_db
from simple_module_db.models.listeners import attach_session_listeners
from simple_module_db.scoping.query_filter import EngineTenancy, bind_engine_policy
from sm_search.cli import build_parser, format_status, run_flush, run_import, run_status
from sm_search.contracts import enqueue_delete, enqueue_reindex_source, enqueue_upsert
from sm_search.contracts.types import SearchSource
from sm_search.core.settings import SearchSettings
from sm_search.core.tenancy import install_guard, tenant_scope
from sm_search.indexing.service import (
    delete_document,
    drain_outbox,
    flush_index,
    get_index_status,
    reindex_source,
    upsert_documents,
)
from sm_search.models import Base
from sm_search.models.document import SearchDocumentRow
from sm_search.models.outbox import SearchOutboxRow
from sm_search.query.engine import search_public
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlmodel import col

from tests.conftest import make_doc, make_memory_source


async def test_indexing_normalizes_naive_sort_date_to_utc(db_session) -> None:
    doc = make_doc(title="Timezone document", sort_date=datetime(2026, 1, 15, 12))
    expected = datetime(2026, 1, 15, 12, tzinfo=UTC)
    await upsert_documents(db_session, "default", [doc])
    await db_session.commit()
    with tenant_scope("default"):
        row = (await db_session.execute(select(SearchDocumentRow))).scalar_one()
        await db_session.refresh(row)
    assert row.sort_date == expected
    assert row.sort_date.tzinfo is UTC
    result = await search_public(
        db_session, "default", "Timezone", [make_memory_source("articles", {})], locale="en"
    )
    assert result.total == 1
    assert result.hits[0].sort_date == expected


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


async def test_outbox_unknown_source_does_not_delete_docs_or_ack(db_session) -> None:
    """Finding 3: draining with empty or subset sources never deletes docs for unloaded sources."""
    await upsert_documents(
        db_session, "default", [make_doc(source_id="articles", doc_id="keep-1", title="Kept Doc")]
    )
    await enqueue_upsert(db_session, "default", "articles", "keep-1")
    await db_session.flush()

    other_src = make_memory_source("pages", {"default": []})
    res_empty = await drain_outbox(db_session, {}, settings=SearchSettings())
    res_subset = await drain_outbox(db_session, {"pages": other_src}, settings=SearchSettings())
    assert res_empty["processed"] == 0
    assert res_subset["processed"] == 0

    with tenant_scope("default"):
        docs = list((await db_session.execute(select(SearchDocumentRow))).scalars())
        queued = list((await db_session.execute(select(SearchOutboxRow))).scalars())
    assert [d.doc_id for d in docs] == ["keep-1"]
    assert len(queued) == 1


async def test_outbox_drain_succeeds_under_strict_multi_tenancy(tmp_path) -> None:
    """Finding 4: cross-tenant outbox drain sets all_tenants=True for strict tenancy."""
    state = init_db(f"sqlite+aiosqlite:///{tmp_path / 'strict.db'}")
    attach_session_listeners(state.sync_session_class)
    bind_engine_policy(state.engine.sync_engine, EngineTenancy(tenant_strict=True))
    install_guard(state.sync_session_class)
    async with state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        store = {
            "t1": [make_doc(tenant_id="t1", doc_id="1", title="Tenant One")],
            "t2": [make_doc(tenant_id="t2", doc_id="2", title="Tenant Two")],
        }
        src = make_memory_source("articles", store)
        async with state.session_factory() as db:
            await enqueue_upsert(db, "t1", "articles", "1")
            await enqueue_upsert(db, "t2", "articles", "2")
            await db.commit()

            summary = await drain_outbox(
                db, {"articles": src}, tenant_id=None, settings=SearchSettings()
            )
            await db.commit()
            assert summary == {"paused": 0, "processed": 2, "failed": 0, "coalesced": 0}
    finally:
        await state.engine.dispose()


async def test_outbox_failed_write_uses_savepoint_and_does_not_poison_session(db_session) -> None:
    """Finding 5: a DB error on one item rolls back its savepoint and still processes the next."""

    async def iter_docs(_db, _tid):
        if False:
            yield make_doc()

    async def flaky_get_document(_db, tid: str, doc_id: str):
        if doc_id == "bad":
            raise IntegrityError("INSERT", {}, Exception("simulated constraint error"))
        return [make_doc(tenant_id=tid, doc_id=doc_id, title="Good Doc")]

    flaky_src = SearchSource(
        id="articles",
        label="Articles",
        label_key="articles.label",
        searchable_fields=("title",),
        filterable_fields=(),
        sortable_fields=("relevance",),
        read_permissions=("articles.view",),
        draft_permissions=(),
        iter_documents=iter_docs,
        get_document=flaky_get_document,
    )

    await enqueue_upsert(db_session, "default", "articles", "bad")
    await enqueue_upsert(db_session, "default", "articles", "good")
    await db_session.flush()

    summary = await drain_outbox(db_session, {"articles": flaky_src}, settings=SearchSettings())
    assert summary == {"paused": 0, "processed": 1, "failed": 1, "coalesced": 0}

    with tenant_scope("default"):
        docs = list((await db_session.execute(select(SearchDocumentRow))).scalars())
        failed_rows = list((await db_session.execute(select(SearchOutboxRow))).scalars())
    assert [d.doc_id for d in docs] == ["good"]
    assert len(failed_rows) == 1
    assert failed_rows[0].doc_id == "bad"
    assert failed_rows[0].attempts == 1
    assert "IntegrityError" in (failed_rows[0].last_error or "")
