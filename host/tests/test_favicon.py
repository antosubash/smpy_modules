"""The demo host serves /favicon.ico anonymously instead of returning 404 (#474)."""

from __future__ import annotations

import asyncio
import importlib
import subprocess
import sys
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "host"))

import records_collections  # noqa: E402, F401

SECRET = "host-favicon-test-secret-key-0123456789"


def _migrate(url: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "host/alembic.ini", "upgrade", "heads"],
        cwd=REPO,
        env={"SM_DATABASE_URL": url, "PATH": ""},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]


@pytest.fixture
def host_app(tmp_path, monkeypatch):
    url = f"sqlite+aiosqlite:///{tmp_path / 'host.db'}"
    _migrate(url)
    monkeypatch.setenv("SM_DATABASE_URL", url)
    monkeypatch.setenv("SM_SECRET_KEY", SECRET)
    sys.modules.pop("main", None)
    try:
        yield importlib.import_module("main").app
    finally:
        sys.modules.pop("main", None)


def test_favicon_answers_200_anonymously_for_get_and_head(host_app, monkeypatch):
    async def setup_done(_app) -> bool:
        return True

    monkeypatch.setattr(host_app.state.sm.setup_registry, "is_setup_complete", setup_done)

    async def exercise():
        async with (
            host_app.router.lifespan_context(host_app),
            AsyncClient(
                transport=ASGITransport(app=host_app),
                base_url="http://localhost",
                follow_redirects=False,
            ) as http,
        ):
            get_resp = await http.get("/favicon.ico")
            head_resp = await http.head("/favicon.ico")
            return get_resp, head_resp

    get_resp, head_resp = asyncio.run(exercise())
    assert get_resp.status_code == 200
    assert get_resp.headers["content-type"].startswith("image/x-icon")
    assert get_resp.headers["x-content-type-options"] == "nosniff"
    assert get_resp.content[:4] == b"\x00\x00\x01\x00"
    assert len(get_resp.content) > 22

    assert head_resp.status_code == 200
    assert head_resp.content == b""
    assert int(head_resp.headers["content-length"]) == len(get_resp.content)


def test_favicon_redirects_to_branding_when_custom_icon_is_set(host_app, monkeypatch):
    async def setup_done(_app) -> bool:
        return True

    monkeypatch.setattr(host_app.state.sm.setup_registry, "is_setup_complete", setup_done)

    async def exercise():
        async with (
            host_app.router.lifespan_context(host_app),
            AsyncClient(
                transport=ASGITransport(app=host_app),
                base_url="http://localhost",
                follow_redirects=False,
            ) as http,
        ):
            host_app.state.branding.settings.favicon_file_id = "abc-123"
            return await http.get("/favicon.ico")

    resp = asyncio.run(exercise())
    assert resp.status_code == 302
    assert resp.headers["location"] == "/api/branding/favicon?v=abc-123"
    assert resp.headers["cache-control"] == "no-cache"
