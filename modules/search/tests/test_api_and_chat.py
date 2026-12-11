"""Tests for Search HTTP API endpoints and optional ChatProvider integration."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from simple_module_core.web.public_routes import PublicRouteRegistry
from simple_module_db import get_db
from simple_module_db.queries.stored_settings import get_overrides
from simple_module_inertia import InertiaConfig, inertia_dependency_factory
from sm_ai.contracts import AiRequestContext
from sm_search.contracts import register_search_source
from sm_search.core import constants
from sm_search.core.settings import SearchServices, SearchSettings, install
from sm_search.indexing.service import upsert_documents
from sm_search.integrations.chat_provider import build_chat_provider
from sm_search.module import SearchModule
from sm_search.web.endpoints.api import router as api_router
from sm_search.web.endpoints.views import admin_router, public_router

from tests.conftest import make_doc, make_memory_source

SOURCE_VIEW = "articles.view"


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


@pytest.mark.parametrize(
    "perms, expected_status, status_status",
    [
        (set(), 403, 403),
        ({SOURCE_VIEW}, 403, 403),
        ({constants.PERM_MANAGE}, 403, 200),
        ({constants.PERM_VIEW}, 200, 403),
        ({constants.PERM_VIEW, SOURCE_VIEW}, 200, 403),
        ({"*"}, 200, 200),
    ],
)
async def test_admin_json_reads_require_search_view(
    db_session, perms, expected_status, status_status
) -> None:
    app = _build_api_app(db_session, user=SimpleNamespace(id="reader"), perms=perms)
    register_search_source(app, make_memory_source("articles", {}, read_permissions=(SOURCE_VIEW,)))
    with TestClient(app) as client:
        assert client.get("/api/search/admin").status_code == expected_status
        assert client.get("/api/search/status").status_code == status_status


@pytest.mark.parametrize(
    "perms, expected_status",
    [
        (set(), 403),
        ({SOURCE_VIEW}, 403),
        ({constants.PERM_MANAGE}, 403),
        ({constants.PERM_VIEW}, 200),
    ],
)
async def test_admin_view_requires_search_view(perms, expected_status) -> None:
    app = _build_api_app(None, user=SimpleNamespace(id="reader"), perms=perms)
    register_search_source(app, make_memory_source("articles", {}, read_permissions=(SOURCE_VIEW,)))
    app.state.inertia_dependency = inertia_dependency_factory(
        InertiaConfig(templates=Jinja2Templates(directory="."), version="test")
    )
    app.include_router(admin_router, prefix=constants.ADMIN_VIEW_PREFIX)
    app.include_router(public_router, prefix=constants.PUBLIC_VIEW_PREFIX)
    headers = {"X-Inertia": "true", "X-Inertia-Version": "test"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        view = await client.get(constants.ADMIN_VIEW_URL, headers=headers)
        assert view.status_code == expected_status
        if expected_status == 200:
            assert view.json()["component"] == "Search/AdminIndex"
        else:
            assert (await client.get("/api/search/admin")).status_code == 403
        assert (await client.get("/search/", headers=headers)).status_code == 200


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

        # Finding 8: pause state is persisted to settings_setting for Celery workers.
        persisted = await get_overrides(db_session, constants.PACKAGE)
        assert persisted.get("indexing_paused") == ("true", "bool")

        r_reindex = client.post(
            "/api/search/reindex", json={"source_id": "articles", "immediate": True}
        )
        assert r_reindex.status_code == 200
        assert r_reindex.json()["indexed"] == {"articles": 2}


async def test_chat_provider_enforces_caller_permissions_with_real_ai_context(db_session) -> None:
    """Finding 12: chat provider constructs a principal from real AiRequestContext."""
    app = FastAPI()
    src = make_memory_source(
        "articles", {}, read_permissions=("news.view",), draft_permissions=("news.edit",)
    )
    register_search_source(app, src)
    await upsert_documents(
        db_session,
        "default",
        [
            make_doc(doc_id="1", title="Published Policy", visibility="public", is_published=True),
            make_doc(doc_id="2", title="Draft Policy", visibility="public", is_published=False),
            make_doc(
                doc_id="3",
                title="Alice Private Policy",
                visibility="private",
                owner_id="alice",
                is_published=True,
            ),
            make_doc(
                doc_id="4",
                title="Bob Private Policy",
                visibility="private",
                owner_id="bob",
                is_published=True,
            ),
        ],
    )

    provider = build_chat_provider(app)
    assert provider.id == "search"
    assert "search_workspace" in provider.policies

    tool_fn = provider.toolset.tools["search_workspace"].function
    ai_ctx = AiRequestContext(
        tenant_id="default",
        user_id="alice",
        roles=frozenset(),
        permissions=frozenset({constants.PERM_VIEW, "news.view"}),
        session=db_session,
    )
    ctx_viewer = SimpleNamespace(deps=SimpleNamespace(ai_context=ai_ctx))
    out = await tool_fn(ctx_viewer, query="Policy")
    assert out["total"] == 2
    assert {h["doc_id"] for h in out["hits"]} == {"1", "3"}


async def test_localized_public_search_routes_registered_as_public() -> None:
    """Finding 11: /{locale}/search routes bypass auth gate via PublicRouteRegistry."""
    app = FastAPI()
    public_routes = PublicRouteRegistry()
    app.state.public_routes = public_routes
    app.state.sm = SimpleNamespace(db=None)
    mod = SearchModule()
    mod.register_settings(app)
    await mod.on_startup(app)

    assert public_routes.matches("GET", "/search")
    assert public_routes.matches("GET", "/search/")
    assert public_routes.matches("GET", "/de/search")
    assert public_routes.matches("GET", "/de/search/")
    assert public_routes.matches("GET", "/en-US/search")
    assert not public_routes.matches("GET", "/admin/search")
    assert not public_routes.matches("GET", "/de/search-index")
