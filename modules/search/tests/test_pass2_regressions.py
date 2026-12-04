"""Regression tests for Pass 2 review findings (exact role ACLs, hybrid union, worker discovery)."""

from __future__ import annotations

import importlib.metadata
from types import SimpleNamespace

from fastapi import FastAPI
from simple_module_db.models.listeners import current_tenant_id
from sm_search.contracts import enqueue_upsert
from sm_search.contracts.registry import (
    clear_process_search_sources,
    discover_worker_search_sources,
    get_search_source,
    register_search_source,
)
from sm_search.contracts.types import SearchSource
from sm_search.core.settings import SearchSettings
from sm_search.indexing import embeddings
from sm_search.indexing.service import drain_outbox, reindex_source, upsert_documents
from sm_search.module import SearchModule
from sm_search.query.engine import search_admin, search_public
from sm_search.web.shared_props import search_shared_props

from tests.conftest import make_doc, make_memory_source


async def test_role_acl_is_exact_case_sensitive_and_no_wildcards(db_session) -> None:
    """Pass 2 #1: finance_admin must not match finance-admin, % must not match, case must match."""
    await upsert_documents(
        db_session,
        "default",
        [
            make_doc(
                doc_id="hyphen",
                title="Budget Sheet",
                visibility="internal",
                allowed_roles=("finance-admin",),
            ),
            make_doc(
                doc_id="lower",
                title="Budget Lower",
                visibility="internal",
                allowed_roles=("finance",),
            ),
        ],
    )
    src = make_memory_source("articles", {}, read_permissions=("articles.view",))

    class _Principal:
        def __init__(self, roles: tuple[str, ...]) -> None:
            self.id = "u1"
            self.roles = roles

    for bad_role in ("finance_admin", "%", "Finance"):
        resp = await search_admin(
            db_session,
            "default",
            "Budget",
            [src],
            {"articles.view"},
            _Principal((bad_role,)),
        )
        matched = [h.doc_id for h in resp.hits]
        assert resp.total == 0, f"Role {bad_role!r} unexpectedly matched {matched}"

    resp_exact = await search_admin(
        db_session,
        "default",
        "Budget",
        [src],
        {"articles.view"},
        _Principal(("finance-admin",)),
    )
    assert [h.doc_id for h in resp_exact.hits] == ["hyphen"]

    resp_lower = await search_admin(
        db_session,
        "default",
        "Budget",
        [src],
        {"articles.view"},
        _Principal(("finance",)),
    )
    assert [h.doc_id for h in resp_lower.hits] == ["lower"]


async def test_hybrid_pagination_union_total_and_tail_beyond_fused(
    db_session, monkeypatch
) -> None:
    """Pass 2 #3: 61 keyword matches + 50 semantic-only matches -> total=111, offset=100 works."""

    class _SplitEmbedder:
        model_name = "split-embed"

        async def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0] if "semonly" in t.lower() else [0.0, 1.0] for t in texts]

        async def embed_query(self, _text: str) -> list[float]:
            return [1.0, 0.0]

    fake = _SplitEmbedder()
    monkeypatch.setattr(embeddings, "resolve_ai_embedder", lambda: (fake, 2, fake.model_name))

    kw_docs = [
        make_doc(doc_id=f"kw-{i:03d}", title=f"Solar Keyword {i}", body="kw match")
        for i in range(61)
    ]
    sem_docs = [
        make_doc(doc_id=f"sem-{i:03d}", title=f"SemOnly Topic {i}", body="semantic match")
        for i in range(50)
    ]
    await upsert_documents(db_session, "default", kw_docs + sem_docs, with_embeddings=True)

    src = make_memory_source("articles", {})
    resp = await search_public(
        db_session,
        "default",
        "Solar",
        [src],
        limit=10,
        offset=100,
        settings=SearchSettings(semantic_enabled=True),
    )
    assert resp.mode == "hybrid"
    assert resp.total == 111
    assert len(resp.hits) == 10
    assert all(h.doc_id.startswith("kw-") for h in resp.hits)


def test_worker_discovers_sources_when_process_registry_is_empty(monkeypatch) -> None:
    """Pass 2 #4: standalone worker discovers sources via entry points or module hooks."""
    clear_process_search_sources()
    ep_src = make_memory_source("ep_docs", {})

    class _FakeEP:
        name = "ep_docs"

        def load(self):
            return lambda: ep_src

    monkeypatch.setattr(
        importlib.metadata,
        "entry_points",
        lambda *, group="": [_FakeEP()] if group == "simple_module_search.sources" else [],
    )
    found_ep = discover_worker_search_sources()
    assert "ep_docs" in found_ep

    # Also test module-hook fallback when no entry points exist.
    clear_process_search_sources()
    hook_src = make_memory_source("mod_docs", {})
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda *, group="": [])
    fake_mod = SimpleNamespace(
        register_search_sources=lambda app: register_search_source(app, hook_src)
    )
    monkeypatch.setattr(
        "simple_module_core.modules.discovery.discover_modules",
        lambda *, strict=False: [fake_mod],
    )
    found_mod = discover_worker_search_sources()
    assert "mod_docs" in found_mod
    clear_process_search_sources()


async def test_startup_registers_discovered_sources_and_shared_props(monkeypatch) -> None:
    """Pass 3 #1 & #3: on_startup registers discovered sources (no overwrite) and shared props."""
    clear_process_search_sources()
    app = FastAPI()
    direct_src = make_memory_source("articles", {}, label="Direct Articles")
    worker_override = make_memory_source("articles", {}, label="Worker Articles")
    worker_extra = make_memory_source("pages", {}, label="Worker Pages")
    register_search_source(app, direct_src)

    monkeypatch.setattr(
        "sm_search.contracts.registry.discover_worker_search_sources",
        lambda: {"articles": worker_override, "pages": worker_extra},
    )
    mod = SearchModule()
    mod.settings = SearchSettings(public_route_prefix="/find")
    mod.register_settings(app)
    await mod.on_startup(app)

    assert get_search_source(app, "articles") is direct_src
    assert get_search_source(app, "pages") is worker_extra

    req = SimpleNamespace(app=app)
    props = await search_shared_props(req)  # type: ignore[arg-type]
    assert props == {"search": {"public_route_prefix": "/find"}}
    clear_process_search_sources()


async def test_source_callbacks_receive_bound_tenant_context(db_session) -> None:
    """Pass 3 #2: iter_documents and get_document run with current_tenant_id bound."""
    observed_iter: list[str | None] = []
    observed_get: list[str | None] = []

    async def iter_docs(_db, tid: str):
        observed_iter.append(current_tenant_id.get())
        yield make_doc(tenant_id=tid, doc_id="1", title="Tenant Bound")

    async def get_doc(_db, tid: str, doc_id: str):
        observed_get.append(current_tenant_id.get())
        return [make_doc(tenant_id=tid, doc_id=doc_id, title="Tenant Bound")]

    src = SearchSource(
        id="articles",
        label="Articles",
        label_key="articles.label",
        searchable_fields=("title",),
        filterable_fields=(),
        sortable_fields=("relevance",),
        read_permissions=("articles.view",),
        draft_permissions=(),
        iter_documents=iter_docs,
        get_document=get_doc,
    )

    assert await reindex_source(db_session, "acme", src) == 1
    assert observed_iter == ["acme"]

    await enqueue_upsert(db_session, "beta", "articles", "2")
    await db_session.flush()
    res = await drain_outbox(db_session, {"articles": src}, settings=SearchSettings())
    assert res["processed"] == 1
    assert observed_get == ["beta"]
