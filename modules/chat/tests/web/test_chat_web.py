"""Web tests for ``/api/chat/context``, ``/chat``, and ``chat_shared_props``."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic_ai.toolsets import FunctionToolset
from sm_ai.contracts import ToolPolicy
from sm_chat.contracts import ChatContext, ChatProvider, ChatSuggestedPrompt, register_chat_provider
from sm_chat.core import constants
from sm_chat.core.settings import ChatServices, ChatSettings, install, reset
from sm_chat.web.endpoints.api import router as api_router
from sm_chat.web.endpoints.views import router as views_router
from sm_chat.web.shared_props import chat_shared_props


def _fake_user(
    *,
    user_id: str = "u1",
    roles: tuple[str, ...] = ("editor",),
    is_token: bool = False,
) -> SimpleNamespace:
    attrs = {"id": user_id, "roles": roles}
    if is_token:
        attrs["scopes"] = ["chat.use"]
    return SimpleNamespace(**attrs)


def _build_app(
    *,
    user: SimpleNamespace | None,
    permissions: set[str],
    drawer_enabled: bool = True,
) -> FastAPI:
    app = FastAPI()
    install(ChatServices(settings=ChatSettings(drawer_enabled=drawer_enabled)))
    app.state.sm_chat = ChatServices(settings=ChatSettings(drawer_enabled=drawer_enabled))

    @app.middleware("http")
    async def _attach_principal(request, call_next):
        request.state.user = user
        request.state.resolved_permissions = set(permissions)
        return await call_next(request)

    app.include_router(api_router, prefix=constants.ROUTE_PREFIX_API)
    app.include_router(views_router, prefix=constants.VIEW_PREFIX)
    return app


def _register_sample_providers(app: FastAPI) -> None:
    news_ts: FunctionToolset[ChatContext] = FunctionToolset()
    pb_ts: FunctionToolset[ChatContext] = FunctionToolset()

    register_chat_provider(
        app,
        ChatProvider(
            id="news",
            title="News",
            instructions="News help",
            toolset=news_ts,
            policies={"list_articles": ToolPolicy(permissions=("news.view",))},
            suggested_prompts=(
                ChatSuggestedPrompt(
                    id="latest-news",
                    label="Latest news",
                    prompt="List recent articles",
                    required_permissions=("news.view",),
                ),
                ChatSuggestedPrompt(
                    id="draft-news",
                    label="Draft article",
                    prompt="Draft an article",
                    required_permissions=("news.edit",),
                ),
            ),
        ),
    )
    register_chat_provider(
        app,
        ChatProvider(
            id="pagebuilder",
            title="PageBuilder",
            instructions="PageBuilder help",
            toolset=pb_ts,
            policies={"list_pages": ToolPolicy(permissions=("pagebuilder.edit",))},
            suggested_prompts=(
                ChatSuggestedPrompt(
                    id="list-pages",
                    label="List pages",
                    prompt="List all pages",
                    required_permissions=("pagebuilder.edit",),
                ),
            ),
        ),
    )


def test_context_endpoint_filters_providers_and_prompts_by_permission() -> None:
    try:
        app = _build_app(
            user=_fake_user(),
            permissions={"chat.use", "news.view"},
            drawer_enabled=False,
        )
        _register_sample_providers(app)

        with patch("sm_chat.web.endpoints.api.ai_status", return_value={"chat": True}):
            resp = TestClient(app).get("/api/chat/context")

        assert resp.status_code == 200
        body = resp.json()
        assert body["agent_id"] == "chat.assistant"
        assert body["drawer_enabled"] is False
        assert body["ai_configured"] is True
        assert body["providers"] == [{"id": "news", "title": "News"}]
        assert body["suggested_prompts"] == [
            {
                "id": "latest-news",
                "provider_id": "news",
                "provider_title": "News",
                "label": "Latest news",
                "prompt": "List recent articles",
            }
        ]
    finally:
        reset()


def test_context_endpoint_rejects_missing_permission_and_anonymous() -> None:
    try:
        denied_app = _build_app(user=_fake_user(), permissions={"news.view"})
        assert TestClient(denied_app).get("/api/chat/context").status_code == 403

        anon_app = _build_app(user=None, permissions=set())
        assert TestClient(anon_app).get("/api/chat/context").status_code in {401, 403}
    finally:
        reset()


def test_chat_index_view_gates_on_permission() -> None:
    try:
        denied_app = _build_app(user=_fake_user(), permissions=set())
        assert TestClient(denied_app).get("/chat/").status_code == 403

        allowed_app = _build_app(user=_fake_user(), permissions={"chat.use"})

        class _StubInertia:
            async def render(self, component: str, props: dict) -> JSONResponse:
                return JSONResponse({"component": component, "props": props})

        from simple_module_hosting.frontend.inertia_deps import get_inertia

        allowed_app.dependency_overrides[get_inertia] = lambda: _StubInertia()
        resp = TestClient(allowed_app).get("/chat/", headers={"X-Inertia": "true"})
        assert resp.status_code == 200
        assert resp.json()["component"] == "Chat/Index"
    finally:
        reset()


async def test_chat_shared_props_visibility_and_drawer_toggle() -> None:
    try:
        app = FastAPI()
        app.state.sm_chat = ChatServices(settings=ChatSettings(drawer_enabled=True))

        anon_req = SimpleNamespace(app=app, state=SimpleNamespace(user=None))
        assert await chat_shared_props(anon_req) == {}

        token_req = SimpleNamespace(
            app=app,
            state=SimpleNamespace(
                user=_fake_user(is_token=True),
                resolved_permissions={"chat.use"},
            ),
        )
        assert await chat_shared_props(token_req) == {}

        no_perm_req = SimpleNamespace(
            app=app,
            state=SimpleNamespace(user=_fake_user(), resolved_permissions=set()),
        )
        assert await chat_shared_props(no_perm_req) == {}

        ok_req = SimpleNamespace(
            app=app,
            state=SimpleNamespace(user=_fake_user(), resolved_permissions={"chat.use"}),
        )
        assert await chat_shared_props(ok_req) == {
            "chat": {"enabled": True, "drawer_enabled": True}
        }

        app.state.sm_chat.settings = ChatSettings(drawer_enabled=False)
        assert await chat_shared_props(ok_req) == {
            "chat": {"enabled": True, "drawer_enabled": False}
        }
    finally:
        reset()
