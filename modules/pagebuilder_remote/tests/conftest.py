"""Shared fixtures for ``smpy_pagebuilder_remote`` unit tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from click.testing import CliRunner
from simple_module_remote import build_cli
from smpy_pagebuilder_remote import PAGEBUILDER_REQUIRED_OPS


class _MemoryKeyring:
    """In-memory keyring backend for isolated CLI tests."""

    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self._data.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self._data[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self._data.pop((service, username), None)


def build_pagebuilder_schema(
    *,
    drop: set[str] | frozenset[str] = frozenset(),
    non_token: set[str] | frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Return a minimal OpenAPI document matching PageBuilder's real operations."""
    spec = {
        "page_builder_list_pages": ("/api/pagebuilder/pages", "get"),
        "page_builder_get_page": ("/api/pagebuilder/pages/{page_id}", "get"),
        "page_builder_update_page": ("/api/pagebuilder/pages/{page_id}", "put"),
        "page_builder_publish_page": ("/api/pagebuilder/pages/{page_id}/publish", "post"),
        "page_builder_create_upload": ("/api/pagebuilder/uploads", "post"),
        "page_builder_update_upload": ("/api/pagebuilder/uploads/{asset_id}", "put"),
    }
    assert set(PAGEBUILDER_REQUIRED_OPS) <= set(spec)
    paths: dict[str, Any] = {
        "/api/_meta/whoami": {
            "get": {"tags": ["Meta"], "operationId": "meta_whoami", "x-sm-token": True}
        }
    }
    for op_id, (path, method) in spec.items():
        if op_id in drop:
            continue
        paths.setdefault(path, {})[method] = {
            "tags": ["PageBuilder"],
            "operationId": op_id,
            "x-sm-token": op_id not in non_token,
        }
    return {"openapi": "3.1.0", "info": {"title": "test", "version": "1.0"}, "paths": paths}


@pytest.fixture
def memory_keyring() -> _MemoryKeyring:
    return _MemoryKeyring()


@pytest.fixture
def schema_builder():
    return build_pagebuilder_schema


@pytest.fixture
def isolated_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    cfg = tmp_path / "xdg_config"
    cache = tmp_path / "xdg_cache"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg))
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    return cfg


@pytest.fixture
def pb_cli(isolated_config: Path, tmp_path: Path):
    """Build a logged-in CLI with the ``pagebuilder`` curated provider enabled."""
    schema_path = tmp_path / "openapi.json"
    schema_path.write_text(json.dumps(build_pagebuilder_schema()), encoding="utf-8")
    defaults_path = tmp_path / "defaults.toml"
    defaults_path.write_text('[curated]\nproviders = ["pagebuilder"]\n', encoding="utf-8")

    def _build(handler, *, protected: bool = False):
        requests: list[httpx.Request] = []
        keyring = _MemoryKeyring()

        def _wrapped(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/_meta/whoami":
                return httpx.Response(
                    200,
                    json={
                        "id": "u1",
                        "email": "editor@example.com",
                        "auth_kind": "pat",
                        "scopes": None,
                        "tenant_id": None,
                        "roles": ["pagebuilder_publisher"],
                    },
                )
            requests.append(req)
            return handler(req)

        cli = build_cli(
            "smdev",
            schema_path,
            defaults_path=defaults_path,
            transport=httpx.MockTransport(_wrapped),
            keyring_backend=keyring,
        )
        runner = CliRunner()
        add_args = ["env", "add", "dev", "--url", "http://localhost:8000"]
        if protected:
            add_args.append("--protected")
        assert runner.invoke(cli, add_args).exit_code == 0
        assert runner.invoke(cli, ["env", "use", "dev"]).exit_code == 0
        assert runner.invoke(cli, ["login", "--token-stdin"], input="tok-secret\n").exit_code == 0
        requests.clear()
        return cli, runner, requests

    return _build
