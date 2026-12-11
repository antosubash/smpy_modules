"""Host root template ``<html lang>`` and post-logout redirect (#558).

Verifies against the demo host's real ``main:app`` that:

* ``host/templates/index.html`` renders ``<html lang>`` from the active request
  locale (``en`` by default, ``de`` after switching to German), rather than
  hard-coding ``en``.
* Signing out via ``POST /users/logout`` (both plain and Inertia requests)
  redirects to ``/users/login`` (200) instead of ``/`` (404).
"""

from __future__ import annotations

import asyncio
import importlib
import json
import re
import sys
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient, Response

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "host"))

_ADMIN_EMAIL = "admin@example.com"
_ADMIN_PASSWORD = "host-lang-logout-test-1"
_BASE_URL = "https://test"
_INERTIA_PAGE_RE = re.compile(
    r'<script[^>]*type="application/json"[^>]*>(.*?)</script>', re.DOTALL
)


@pytest.fixture
def host_app(migrated_db, monkeypatch):
    url = f"sqlite+aiosqlite:///{migrated_db}"
    monkeypatch.setenv("SM_DATABASE_URL", url)
    monkeypatch.setenv("SM_I18N_SUPPORTED_LOCALES", '["en","de"]')
    monkeypatch.setenv("SM_USERS_BOOTSTRAP_EMAIL", _ADMIN_EMAIL)
    monkeypatch.setenv("SM_USERS_BOOTSTRAP_PASSWORD", _ADMIN_PASSWORD)
    sys.modules.pop("main", None)
    try:
        yield importlib.import_module("main").app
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


def test_html_lang_follows_active_locale(host_app) -> None:
    async def run() -> None:
        async with host_app.router.lifespan_context(host_app):
            transport = ASGITransport(app=host_app)
            async with AsyncClient(transport=transport, base_url=_BASE_URL) as client:
                en_page = await client.get("/users/login")
                assert en_page.status_code == 200
                assert '<html lang="en">' in en_page.text

                await _sign_in(client, login_page=en_page)

                switch = await client.post(
                    "/i18n/set-locale",
                    data={"locale": "de"},
                    headers={"referer": f"{_BASE_URL}/dashboard/"},
                )
                assert switch.status_code == 303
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

    asyncio.run(run())


@pytest.mark.parametrize("inertia", [False, True])
def test_logout_redirects_to_login_page_not_root_404(host_app, inertia: bool) -> None:
    async def run() -> None:
        async with host_app.router.lifespan_context(host_app):
            transport = ASGITransport(app=host_app)
            async with AsyncClient(transport=transport, base_url=_BASE_URL) as client:
                version = await _sign_in(client)

                inertia_headers = (
                    {"X-Inertia": "true", "X-Inertia-Version": version} if inertia else {}
                )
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

    asyncio.run(run())
