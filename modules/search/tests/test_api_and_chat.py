"""Tests for Search HTTP API endpoints and optional ChatProvider integration."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from simple_module_db import get_db
from sm_search.contracts import register_search_source
from sm_search.core import constants
from sm_search.core.settings import SearchServices, SearchSettings, install
from sm_search.indexing.service import upsert_documents
from sm_search.integrations.chat_provider import build_chat_provider
from sm_search.web.endpoints.api import router as api_router

from tests.conftest import make_doc, make_memory_source


def _build_api_app(
    db_session, *, user=None, perms: set[str] | None = None, settings: SearchSettings | None = None
) -> FastAPI:
    app = FastAPI()
    cfg = settings or SearchSettings()
    svc = SearchServices(settings=cfg)
    install(svc)
    setattr(app.state, constants.PACKAGE, svc)

    @app.middleware("http")
    async def _inject_auth(request: Request, call_next):
        request.state.user = user
        request.state.resolved_permissions = perms if perms is not None else set()
        return await call_next(request)

    async def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    app.include_router(api_router, prefix=constants.ROUTE_PREFIX_API)
    return app


async def test_public_and_admin_api_endpoints(db_session) -> None:
    store = {
        "default": [
            make_doc(
                doc_id="1", title="Public Energy Guide", visibility="public", is_published=True
            ),
            make_doc(
                doc_id="2", title="Draft Energy Guide", visibility="public", is_published=False
            ),
        ]
    }
    src = make_memory_source(
        "articles", store, read_permissions=("news.view",), draft_permissions=("news.edit",)
    )
    await upsert_documents(db_session, "default", store["default"])
    await db_session.commit()

    # Anonymous user: public endpoints work, admin endpoint returns 401.
    anon_app = _build_api_app(db_session, user=None, perms=set())
    register_search_source(anon_app, src)
    with TestClient(anon_app) as client:
        r_pub = client.get("/api/search/public", params={"q": "Energy"})
        assert r_pub.status_code == 200
        assert r_pub.json()["total"] == 1
        assert [h["doc_id"] for h in r_pub.json()["hits"]] == ["1"]

        r_sug = client.get("/api/search/public/suggest", params={"q": "Public"})
        assert r_sug.status_code == 200
        assert len(r_sug.json()["suggestions"]) == 1

        r_adm = client.get("/api/search/admin", params={"q": "Energy"})
        assert r_adm.status_code == 401

    # Disabled public search returns 404.
    disabled_app = _build_api_app(db_session, settings=SearchSettings(public_enabled=False))
    register_search_source(disabled_app, src)
    with TestClient(disabled_app) as client:
        assert client.get("/api/search/public", params={"q": "Energy"}).status_code == 404
        assert client.get("/api/search/public/suggest", params={"q": "Energy"}).status_code == 404

    # Admin user with full permissions can query admin, check status, pause/resume, and reindex.
    admin_user = SimpleNamespace(id="admin-1")
    admin_app = _build_api_app(
        db_session,
        user=admin_user,
        perms={constants.PERM_VIEW, constants.PERM_MANAGE, "news.view", "news.edit"},
    )
    register_search_source(admin_app, src)
    with TestClient(admin_app) as client:
        r_adm = client.get("/api/search/admin", params={"q": "Energy"})
        assert r_adm.status_code == 200
        assert r_adm.json()["total"] == 2

        r_status = client.get("/api/search/status")
        assert r_status.status_code == 200
        assert r_status.json()["total_documents"] == 2

        r_pause = client.post("/api/search/pause", json={"paused": True})
        assert r_pause.status_code == 200
        assert r_pause.json()["indexing_paused"] is True

        r_reindex = client.post(
            "/api/search/reindex", json={"source_id": "articles", "immediate": True}
        )
        assert r_reindex.status_code == 200
        assert r_reindex.json()["indexed"] == {"articles": 2}


async def test_chat_provider_enforces_caller_permissions(db_session) -> None:
    app = FastAPI()
    src = make_memory_source(
        "articles", {}, read_permissions=("news.view",), draft_permissions=("news.edit",)
    )
    register_search_source(app, src)
    await upsert_documents(
        db_session,
        "default",
        [
            make_doc(doc_id="1", title="Published Policy", is_published=True),
            make_doc(doc_id="2", title="Draft Policy", is_published=False),
        ],
    )

    provider = build_chat_provider(app)
    assert provider.id == "search"
    assert "search_workspace" in provider.policies

    tool_fn = provider.toolset.tools["search_workspace"].function
    ctx_viewer = SimpleNamespace(
        deps=SimpleNamespace(
            ai_context=SimpleNamespace(
                session=db_session,
                tenant_id="default",
                permissions={constants.PERM_VIEW, "news.view"},
                user=SimpleNamespace(id="u1"),
            )
        )
    )
    out = await tool_fn(ctx_viewer, query="Policy")
    assert out["total"] == 1
    assert [h["doc_id"] for h in out["hits"]] == ["1"]
