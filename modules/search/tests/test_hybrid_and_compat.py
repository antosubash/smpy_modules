"""Tests for optional hybrid RRF ranking, public-only embeddings, and SM033 compatibility."""

from __future__ import annotations

from sm_search.core import constants
from sm_search.core.settings import SearchSettings
from sm_search.core.tenancy import tenant_scope
from sm_search.indexing import compatibility, embeddings
from sm_search.indexing.service import upsert_documents
from sm_search.models.embedding import SearchEmbeddingRow
from sm_search.query.engine import search_public
from sqlalchemy import select

from tests.conftest import make_doc, make_memory_source


class _FakeEmbedder:
    model_name = "test-embed-v1"

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[str] = []

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if self.fail:
            raise RuntimeError("provider down")
        self.calls.extend(texts)
        return [self._vec(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        if self.fail:
            raise RuntimeError("provider down")
        return self._vec(text)

    @staticmethod
    def _vec(text: str) -> list[float]:
        low = text.lower()
        if "solar" in low or "renewable" in low:
            return [1.0, 0.0, 0.0]
        return [0.0, 1.0, 0.0]


async def test_embeddings_public_only_dedup_and_unpublish_cleanup(db_session, monkeypatch) -> None:
    fake = _FakeEmbedder()
    monkeypatch.setattr(embeddings, "resolve_ai_embedder", lambda: (fake, 3, fake.model_name))

    pub = make_doc(doc_id="1", title="Solar Guide", visibility="public", is_published=True)
    priv = make_doc(doc_id="2", title="Private Solar", visibility="private", is_published=True)
    draft = make_doc(doc_id="3", title="Draft Solar", visibility="public", is_published=False)
    no_emb = make_doc(
        doc_id="4", title="Record Solar", visibility="public", is_published=True, embeddable=False
    )

    await upsert_documents(db_session, "default", [pub, priv, draft, no_emb], with_embeddings=True)
    assert len(fake.calls) == 1

    # Re-upserting unchanged doc skips re-embedding via content_hash dedup.
    await upsert_documents(db_session, "default", [pub], with_embeddings=True)
    assert len(fake.calls) == 1

    # Unpublishing removes the stored embedding immediately.
    pub_unpublished = make_doc(
        doc_id="1", title="Solar Guide", visibility="public", is_published=False
    )
    await upsert_documents(db_session, "default", [pub_unpublished], with_embeddings=True)
    with tenant_scope("default"):
        rows = list((await db_session.execute(select(SearchEmbeddingRow))).scalars())
    assert rows == []


async def test_hybrid_rrf_and_graceful_fallback(db_session, monkeypatch) -> None:
    fake = _FakeEmbedder()
    monkeypatch.setattr(embeddings, "resolve_ai_embedder", lambda: (fake, 3, fake.model_name))

    await upsert_documents(
        db_session,
        "default",
        [
            make_doc(
                doc_id="1", title="Renewable Energy Overview", summary="Clean power", body="Panels"
            ),
            make_doc(doc_id="2", title="Cooking Recipes", summary="Pasta", body="Tomatoes"),
        ],
        with_embeddings=True,
    )

    src = make_memory_source("articles", {})
    sem_cfg = SearchSettings(semantic_enabled=True)
    # Query "solar" does not match text literally, but matches doc 1 semantically via RRF.
    resp = await search_public(db_session, "default", "solar", [src], settings=sem_cfg)
    assert resp.mode == "hybrid"
    assert [h.doc_id for h in resp.hits] == ["1"]

    # When embedder fails, search degrades gracefully to keyword-only (no 500).
    failing = _FakeEmbedder(fail=True)
    monkeypatch.setattr(embeddings, "resolve_ai_embedder", lambda: (failing, 3, failing.model_name))
    resp_kw = await search_public(db_session, "default", "Renewable", [src], settings=sem_cfg)
    assert resp_kw.mode == "keyword"
    assert [h.doc_id for h in resp_kw.hits] == ["1"]


async def test_sm033_embedding_dim_mismatch_check(db_session, monkeypatch) -> None:
    fake = _FakeEmbedder()
    monkeypatch.setattr(embeddings, "resolve_ai_embedder", lambda: (fake, 3, fake.model_name))
    await upsert_documents(
        db_session,
        "default",
        [make_doc(doc_id="1", title="Solar Guide")],
        with_embeddings=True,
    )

    # Configured dim changes from 3 to 1536 -> SM033 warning reported.
    monkeypatch.setattr(compatibility, "resolve_ai_embedder", lambda: (fake, 1536, "new-model"))
    issues = await compatibility.check_search_compatibility(
        db_session, settings=SearchSettings(semantic_enabled=True)
    )
    assert len(issues) == 1
    assert issues[0].upgrade_id == constants.COMPAT_EMBEDDING_MISMATCH_ID
    assert issues[0].severity == "warning"
    assert "smpy search import --embeddings" in (issues[0].remediation() or "")

    # Disabled semantic search reports zero issues.
    assert (
        await compatibility.check_search_compatibility(
            db_session, settings=SearchSettings(semantic_enabled=False)
        )
        == []
    )
