"""Token scopes gate admin reads and writes with the real framework dependencies."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, Depends
from simple_module_hosting.auth.api_equivalent import view_route_offenders
from simple_module_hosting.auth.token_guard import token_route_guard
from simple_module_hosting.boot._openapi import install_openapi_filter

from tests.support.app import _build_app, _client_for
from tests.support.stub_auth import _StubAuthMiddleware

EDIT = "pagebuilder.edit"
PUBLISH = "pagebuilder.publish"
APPROVE = "pagebuilder.approve"


@asynccontextmanager
async def token_client(tmp_path, scopes, *, roles=("admin",), role_map=None, auth_kind="pat"):
    app, cleanup = await _build_app(
        tmp_path, requires_auth=True, csrf_protect=True, inject_user=False, role_map=role_map
    )
    # The bare test app needs the host's global token guard as well as its route wiring.
    app.router.dependencies.append(Depends(token_route_guard))
    # Re-inclusion compiles the global dependency into the effective route trees.
    routes = list(app.router.routes)
    app.router.routes.clear()
    router = APIRouter()
    router.routes.extend(routes)
    app.include_router(router)
    user = SimpleNamespace(
        id="token-owner",
        roles=list(roles),
        scopes=list(scopes),
        auth_kind=auth_kind,
        required_permission="api_tokens.use",
        tenant_id=None,
    )
    app.add_middleware(_StubAuthMiddleware, user=user)
    install_openapi_filter(app)
    try:
        async with _client_for(app) as client:
            client.headers["Authorization"] = "Bearer smpat_test"
            yield client, app
    finally:
        await cleanup()


@pytest.mark.parametrize("scope", [EDIT, PUBLISH, APPROVE])
async def test_each_pagebuilder_scope_admits_admin_reads(tmp_path, scope):
    async with token_client(tmp_path, [scope]) as (client, _):
        for path in ("pages", "locales", "uploads", "layout", "pages/templates"):
            response = await client.get(f"/api/pagebuilder/{path}")
            assert response.status_code == 200, response.text


@pytest.mark.parametrize("auth_kind", ["pat", "service"])
async def test_token_crud_without_csrf_header(tmp_path, auth_kind):
    async with token_client(tmp_path, [EDIT, PUBLISH, APPROVE], auth_kind=auth_kind) as (client, _):
        created = await client.post(
            "/api/pagebuilder/pages", json={"title": "Token", "slug": "token"}
        )
        assert created.status_code == 201, created.text
        path = f"/api/pagebuilder/pages/{created.json()['id']}"
        assert (await client.get(path)).json()["title"] == "Token"
        updated = await client.put(path, json={"title": "Changed"})
        assert updated.status_code == 200, updated.text
        assert updated.json()["title"] == "Changed"
        published = await client.post(f"{path}/publish", json={})
        assert published.status_code == 200, published.text
        assert published.json()["status"] == "published"
        assert (await client.delete(path)).status_code == 204


@pytest.mark.parametrize("scopes", [[], ["news.edit"], ["*"]])
async def test_unrelated_or_empty_scopes_refused(tmp_path, scopes):
    async with token_client(tmp_path, scopes) as (client, _):
        assert (await client.get("/api/pagebuilder/pages")).status_code == 403
        response = await client.post("/api/pagebuilder/pages", json={"title": "No", "slug": "no"})
        assert response.status_code == 403


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("POST", "/pages", {"title": "No", "slug": "no"}),
        ("PUT", "/pages/1", {"title": "No"}),
        ("DELETE", "/pages/1", None),
        ("POST", "/pages/1/publish", {}),
    ],
)
async def test_approve_scope_cannot_edit_or_publish(tmp_path, method, path, body):
    async with token_client(tmp_path, [APPROVE]) as (client, _):
        response = await client.request(method, f"/api/pagebuilder{path}", json=body)
        assert response.status_code == 403, response.text


async def test_scope_does_not_grant_permission_owner_lacks(tmp_path):
    async with token_client(
        tmp_path, [EDIT], roles=("reader",), role_map={"reader": ["api_tokens.use"]}
    ) as (
        client,
        _,
    ):
        assert (await client.get("/api/pagebuilder/pages")).status_code == 403


async def test_openapi_advertises_token_capable_operations(tmp_path):
    async with token_client(tmp_path, [EDIT]) as (_, app):
        schema = app.openapi()
        for path, operations in schema["paths"].items():
            if path.startswith("/api/pagebuilder/"):
                for operation in operations.values():
                    assert operation["x-sm-token"] is True, path


async def test_pagebuilder_has_zero_view_route_offenders(tmp_path):
    async with token_client(tmp_path, [EDIT]) as (_, app):
        assert view_route_offenders(app) == []


async def test_curated_provider_operation_ids_match_host_schema(tmp_path):
    async with token_client(tmp_path, [EDIT]) as (_, app):
        operations = {
            operation["operationId"]
            for methods in app.openapi()["paths"].values()
            for operation in methods.values()
        }
        assert {
            "page_builder_list_pages",
            "page_builder_get_page",
            "page_builder_update_page",
            "page_builder_publish_page",
            "page_builder_create_upload",
        } <= operations


async def test_token_cannot_read_inertia_views(tmp_path):
    async with token_client(tmp_path, [EDIT]) as (client, _):
        response = await client.get("/pagebuilder/", headers={"X-Inertia": "true"})
        assert response.status_code == 403


async def test_bearer_header_does_not_exempt_browser_session_from_csrf(csrf_client):
    response = await csrf_client.post(
        "/api/pagebuilder/pages",
        json={"title": "No", "slug": "no"},
        headers={"Authorization": "Bearer smpat_unresolved"},
    )
    assert response.status_code == 403
    assert "CSRF" in response.json()["detail"]


async def test_editor_token_can_upload_media(tmp_path):
    from tests.support.app import PNG_BYTES

    async with token_client(tmp_path, [EDIT]) as (client, _):
        uploaded = await client.post(
            "/api/pagebuilder/uploads",
            files={"file": ("photo.png", PNG_BYTES, "image/png")},
        )
        assert uploaded.status_code == 201, uploaded.text
        asset_id = uploaded.json()["id"]
        detail = await client.get(f"/api/pagebuilder/uploads/{asset_id}")
        assert detail.status_code == 200
        assert detail.json()["asset"]["id"] == asset_id
