"""Old AI view links stay usable without moving the JSON API."""

import pytest
from httpx import ASGITransport, AsyncClient
from sm_ai.core import services

from tests.support.ai_test_stubs import GrantAll
from tests.web.test_ai_csrf import INERTIA, _app


@pytest.mark.parametrize("method", ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
@pytest.mark.parametrize(
    "path",
    ["/ai", "/ai/", "/ai/nested/screen?tab=usage&tag=a%2Fb&tag=c", "/ai/escaped%2Fpath?tab=%C3%A4"],
)
async def test_old_view_prefix_redirects_permanently_with_path_and_query(tmp_path, method, path):
    try:
        async with AsyncClient(
            transport=ASGITransport(app=_app(tmp_path, GrantAll)), base_url="http://test"
        ) as client:
            response = await client.request(method, path, follow_redirects=False)
        assert response.status_code == 308
        assert response.headers["location"] == "/admin" + path
    finally:
        services.reset()


@pytest.mark.parametrize(
    ("path", "root_path", "target"),
    [
        ("/%61i/", "", "/admin/ai/"),
        ("/a%69/escaped%2Fpath", "", "/admin/ai/escaped%2Fpath"),
        ("/console/ai/escaped%2Fpath", "/console", "/console/admin/ai/escaped%2Fpath"),
        ("/ai/escaped%2Fpath", "/console", "/console/admin/ai/escaped%2Fpath"),
    ],
)
async def test_redirect_replaces_the_routed_prefix(tmp_path, path, root_path, target):
    try:
        async with AsyncClient(
            transport=ASGITransport(app=_app(tmp_path, GrantAll), root_path=root_path),
            base_url="http://test",
        ) as client:
            response = await client.get(path + "?tag=a%2Fb&tag=c", follow_redirects=False)
        assert response.status_code == 308
        assert response.headers["location"] == target + "?tag=a%2Fb&tag=c"
    finally:
        services.reset()


async def test_new_view_and_original_api_are_served(tmp_path):
    try:
        async with AsyncClient(
            transport=ASGITransport(app=_app(tmp_path, GrantAll)), base_url="http://test"
        ) as client:
            page = await client.get("/admin/ai/", headers=INERTIA)
            api = await client.get("/api/ai/settings")
            moved_api = await client.get("/api/admin/ai/settings")
        assert page.status_code == 200
        assert page.json()["component"] == "Ai/Settings"
        assert api.status_code == 200
        assert moved_api.status_code == 404
    finally:
        services.reset()
