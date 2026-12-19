"""Host root template ``<html lang>``, locale switching, and post-logout redirect (#558)."""

from __future__ import annotations

import pytest
import pytest_asyncio
from fastapi.routing import iter_route_contexts
from host_harness import boot_host_app
from httpx import ASGITransport, AsyncClient, Response
from simple_module_test import inertia_page

_ADMIN_EMAIL = "admin@example.com"
_ADMIN_PASSWORD = "host-lang-logout-test-1"
_BASE_URL = "https://test"


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def host_app(migrated_sqlite_template, tmp_path_factory):
    async with boot_host_app(
        migrated_sqlite_template,
        tmp_path_factory.mktemp("host-lang-logout"),
        SM_I18N_SUPPORTED_LOCALES='["en","de"]',
        SM_USERS_BOOTSTRAP_EMAIL=_ADMIN_EMAIL,
        SM_USERS_BOOTSTRAP_PASSWORD=_ADMIN_PASSWORD,
    ) as app:
        yield app


async def _sign_in(client: AsyncClient, login_page: Response | None = None) -> str:
    if login_page is None:
        login_page = await client.get("/users/login")
        assert login_page.status_code == 200
    page = inertia_page(login_page)
    csrf = page.props["csrfToken"]
    response = await client.post(
        "/api/users/auth/login",
        data={"username": _ADMIN_EMAIL, "password": _ADMIN_PASSWORD},
        headers={"origin": _BASE_URL, "x-csrf-token": csrf},
    )
    assert response.status_code == 204
    return str(page.version)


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


@pytest.mark.asyncio(loop_scope="module")
async def test_locale_switch_preserves_same_origin_query_anonymously(host_app) -> None:
    async with AsyncClient(transport=ASGITransport(app=host_app), base_url=_BASE_URL) as client:
        response = await client.post(
            "/i18n/set-locale",
            data={"locale": "de"},
            headers={"referer": f"{_BASE_URL}/pagebuilder/?tab=2"},
        )
    assert response.status_code == 303
    assert response.headers["location"] == "/pagebuilder/?tab=2"
    assert response.cookies["locale"] == "de"


@pytest.mark.parametrize(
    "referer",
    [
        "https://evil.example/x",
        "//evil.example/x",
        "javascript:alert(1)",
        f"{_BASE_URL}/\\evil.example",
        "/\\evil.example",
        None,
    ],
)
@pytest.mark.asyncio(loop_scope="module")
async def test_locale_switch_never_redirects_off_site(host_app, referer: str | None) -> None:
    headers = {"referer": referer} if referer is not None else {}
    async with AsyncClient(transport=ASGITransport(app=host_app), base_url=_BASE_URL) as client:
        response = await client.post("/i18n/set-locale", data={"locale": "de"}, headers=headers)
    assert response.headers["location"] == "/"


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
