"""The demo host serves /favicon.ico anonymously instead of returning 404 (#474)."""

from __future__ import annotations

import asyncio
import importlib
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from branding.core.settings import BrandingSettings
from branding.core.tenant_branding import ResolvedBranding
from file_storage.files.service import RedirectDownload, StoredFileNotFoundError, StreamDownload
from httpx import ASGITransport, AsyncClient

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "host"))

import favicon as host_favicon  # noqa: E402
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


class _StubStorage:
    def __init__(self, files: dict[uuid.UUID, bytes], *, redirect: bool = False) -> None:
        self._files = files
        self.redirect = redirect

    async def download(
        self, file_id: uuid.UUID, *, platform: bool = False
    ) -> StreamDownload | RedirectDownload:
        data = self._files.get(file_id)
        if data is None:
            raise StoredFileNotFoundError(str(file_id))
        meta = SimpleNamespace(
            content_type="image/x-icon",
            size_bytes=len(data),
            checksum_sha256="deadbeef",
        )
        if self.redirect:
            return RedirectDownload(
                file=meta, url="https://bucket.example/icon?X-Amz-Signature=GET"
            )

        async def _body():
            yield data

        return StreamDownload(file=meta, body=_body())


def test_favicon_answers_200_anonymously_with_revalidation_and_etag(host_app, monkeypatch):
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
            not_mod = await http.get(
                "/favicon.ico",
                headers={"If-None-Match": get_resp.headers["etag"]},
            )
            return get_resp, head_resp, not_mod

    get_resp, head_resp, not_mod = asyncio.run(exercise())
    assert get_resp.status_code == 200
    assert get_resp.headers["content-type"].startswith("image/x-icon")
    assert get_resp.headers["cache-control"] == "no-cache"
    assert get_resp.headers["x-content-type-options"] == "nosniff"
    assert get_resp.content[:4] == b"\x00\x00\x01\x00"
    assert len(get_resp.content) > 22

    assert head_resp.status_code == 200
    assert head_resp.content == b""
    assert int(head_resp.headers["content-length"]) == len(get_resp.content)
    assert head_resp.headers["cache-control"] == "no-cache"

    assert not_mod.status_code == 304
    assert not_mod.content == b""


def test_favicon_transition_and_head_with_custom_branding(host_app, monkeypatch):
    """Configuring a custom favicon immediately switches GET to redirect to
    ``/api/branding/favicon`` (200 when followed) and serves HEAD directly
    without 405."""
    async def setup_done(_app) -> bool:
        return True

    monkeypatch.setattr(host_app.state.sm.setup_registry, "is_setup_complete", setup_done)
    file_id = uuid.uuid4()
    custom_bytes = host_favicon.DEFAULT_ICO
    stub = _StubStorage({file_id: custom_bytes})

    from file_storage.web.deps import get_file_storage_service

    host_app.dependency_overrides[get_file_storage_service] = lambda: stub

    async def exercise():
        async with (
            host_app.router.lifespan_context(host_app),
            AsyncClient(
                transport=ASGITransport(app=host_app),
                base_url="http://localhost",
                follow_redirects=False,
            ) as http,
            AsyncClient(
                transport=ASGITransport(app=host_app),
                base_url="http://localhost",
                follow_redirects=True,
            ) as follow_http,
        ):
            before = await http.get("/favicon.ico")
            host_app.state.branding.settings.favicon_file_id = str(file_id)
            redirect = await http.get("/favicon.ico")
            followed_get = await follow_http.get("/favicon.ico")
            followed_head = await follow_http.head("/favicon.ico")
            stub.redirect = True
            s3_head = await http.head("/favicon.ico")
            return before, redirect, followed_get, followed_head, s3_head

    before, redirect, followed_get, followed_head, s3_head = asyncio.run(exercise())
    assert before.status_code == 200
    assert before.headers["cache-control"] == "no-cache"

    assert redirect.status_code == 302
    assert redirect.headers["location"] == f"/api/branding/favicon?v={file_id}"
    assert redirect.headers["cache-control"] == "no-cache"

    assert followed_get.status_code == 200
    assert followed_get.content == custom_bytes

    assert followed_head.status_code == 200
    assert followed_head.content == b""
    assert int(followed_head.headers["content-length"]) == len(custom_bytes)

    # S3 RedirectDownload: HEAD answers 200 locally instead of redirecting to a GET-signed URL.
    assert s3_head.status_code == 200
    assert s3_head.content == b""
    assert int(s3_head.headers["content-length"]) == len(custom_bytes)
    assert s3_head.headers["etag"] == '"deadbeef"'


def test_favicon_resolves_tenant_only_and_inherited_branding(host_app, monkeypatch):
    """In multi-tenant hosts, a tenant-only favicon redirects privately and an
    inherited system favicon is still picked up."""
    async def setup_done(_app) -> bool:
        return True

    monkeypatch.setattr(host_app.state.sm.setup_registry, "is_setup_complete", setup_done)
    tenant_icon = str(uuid.uuid4())
    system_icon = str(uuid.uuid4())

    resolved_state: dict[str, ResolvedBranding] = {}

    async def fake_resolve(_request):
        return resolved_state["current"]

    monkeypatch.setattr(host_favicon, "resolve_branding", fake_resolve)

    async def exercise():
        async with (
            host_app.router.lifespan_context(host_app),
            AsyncClient(
                transport=ASGITransport(app=host_app),
                base_url="http://localhost",
                follow_redirects=False,
            ) as http,
        ):
            # Tenant sets its own favicon while system has none.
            resolved_state["current"] = ResolvedBranding(
                settings=BrandingSettings(favicon_file_id=tenant_icon),
                tenant_id="acme",
                tenant_fields=frozenset({"favicon_file_id"}),
            )
            tenant_resp = await http.get("/favicon.ico")

            # Another tenant inherits the system favicon.
            resolved_state["current"] = ResolvedBranding(
                settings=BrandingSettings(favicon_file_id=system_icon),
                tenant_id="globex",
                tenant_fields=frozenset(),
            )
            inherited_resp = await http.get("/favicon.ico")
            return tenant_resp, inherited_resp

    tenant_resp, inherited_resp = asyncio.run(exercise())
    assert tenant_resp.status_code == 302
    assert tenant_resp.headers["location"] == f"/api/branding/favicon?v={tenant_icon}"
    assert tenant_resp.headers["cache-control"] == "private, no-cache"

    assert inherited_resp.status_code == 302
    assert inherited_resp.headers["location"] == f"/api/branding/favicon?v={system_icon}"
    assert inherited_resp.headers["cache-control"] == "private, no-cache"
