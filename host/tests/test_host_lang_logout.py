"""Host root template ``<html lang>``, locale switching, and post-logout redirect (#558)."""

from __future__ import annotations

import importlib
import json
import re
import shutil
import sys

import pytest
import pytest_asyncio
from fastapi.routing import iter_route_contexts
from httpx import ASGITransport, AsyncClient, Response

_ADMIN_EMAIL = "admin@example.com"
_ADMIN_PASSWORD = "host-lang-logout-test-1"
_BASE_URL = "https://test"
_INERTIA_PAGE_RE = re.compile(
    r'<script[^>]*type="application/json"[^>]*>(.*?)</script>', re.DOTALL
)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def host_app(migrated_sqlite_template, tmp_path_factory):
    path = tmp_path_factory.mktemp("host-lang-logout") / "host.db"
    shutil.copy2(migrated_sqlite_template, path)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("SM_DATABASE_URL", f"sqlite+aiosqlite:///{path}")
        mp.setenv("SM_I18N_SUPPORTED_LOCALES", '["en","de"]')
        mp.setenv("SM_USERS_BOOTSTRAP_EMAIL", _ADMIN_EMAIL)
        mp.setenv("SM_USERS_BOOTSTRAP_PASSWORD", _ADMIN_PASSWORD)
        sys.modules.pop("main", None)
        try:
            app = importlib.import_module("main").app
            async with app.router.lifespan_context(app):
                yield app
        finally:
            sys.modules.pop("main", None)


def _extract_inertia_page(html: str) -> dict:
    match = _INERTIA_PAGE_RE.search(html)
    assert match is not None, "Expected Inertia page JSON script in HTML response"
    return json.loads(match.group(1))


async def _sign_in(client: AsyncClient, login_page: Response | None = None) -> str:
    if login_page is None:
        login_page = await client.get("/users/login")
        assert login_page.status_code == 200
    page = _extract_inertia_page(login_page.text)
    csrf = page["props"]["csrfToken"]
    response = await client.post(
        "/api/users/auth/login",
        data={"username": _ADMIN_EMAIL, "password": _ADMIN_PASSWORD},
        headers={"origin": _BASE_URL, "x-csrf-token": csrf},
    )
    assert response.status_code == 204
    return str(page["version"])


@pytest.mark.asyncio(loop_scope="module")
async def test_html_lang_follows_active_locale_and_guards_switch(host_app) -> None:
    routes = [r for r in iter_route_contexts(host_app.routes) if r.path == "/i18n/set-locale"]
    assert len(routes) == 1

    transport = ASGITransport(app=host_app)
    async with AsyncClient(transport=transport, base_url=_BASE_URL) as client:
        en_page = await client.get("/users/login")
        assert en_page.status_code == 200
        assert '<html lang="en">' in en_page.text

        await _sign_in(client, login_page=en_page)

        unsupported = await client.post(
            "/i18n/set-locale", data={"locale": "fr"}, headers={"referer": f"{_BASE_URL}/ai/"}
        )
        assert unsupported.status_code == 422
        assert "locale" not in unsupported.cookies

        offsite = await client.post(
            "/i18n/set-locale",
            data={"locale": "de"},
            headers={"referer": "https://evil.example/x"},
        )
        assert offsite.status_code == 303
        assert offsite.headers["location"] == "/"

        switch = await client.post(
            "/i18n/set-locale",
            data={"locale": "de"},
            headers={"referer": f"{_BASE_URL}/dashboard/"},
        )
        assert switch.status_code == 303
        assert switch.headers["location"] == "/dashboard/"
        assert switch.cookies["locale"] == "de"

        de_console = await client.get("/dashboard/")
        assert de_console.status_code == 200
        assert '<html lang="de">' in de_console.text

        # After signing out, the login page keeps the German locale too.
        logout = await client.post("/users/logout", headers={"origin": _BASE_URL})
        assert logout.status_code == 303
        de_login = await client.get(logout.headers["location"])
        assert de_login.status_code == 200
        assert '<html lang="de">' in de_login.text


@pytest.mark.parametrize("inertia", [False, True])
@pytest.mark.asyncio(loop_scope="module")
async def test_logout_redirects_to_login_page_not_root_404(host_app, inertia: bool) -> None:
    transport = ASGITransport(app=host_app)
    async with AsyncClient(transport=transport, base_url=_BASE_URL) as client:
        version = await _sign_in(client)

        inertia_headers = {"X-Inertia": "true", "X-Inertia-Version": version} if inertia else {}
        logout = await client.post(
            "/users/logout", headers={"origin": _BASE_URL, **inertia_headers}
        )
        assert logout.status_code == 303
        assert logout.headers["location"] == "/users/login"

        landing = await client.get(logout.headers["location"], headers=inertia_headers)
        assert landing.status_code == 200
        if inertia:
            assert landing.headers.get("x-inertia") == "true"
            payload = landing.json()
            assert payload["url"] == "/users/login"
            assert "login" in payload["component"].lower()
