"""Provider discovery, gating, raw fallback, and import-hygiene tests."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import httpx
from click.testing import CliRunner
from simple_module_remote import build_cli
from simple_module_remote.curated.loader import load_providers

FORBIDDEN_IMPORTS = (
    "pagebuilder",
    "fastapi",
    "sqlmodel",
    "sqlalchemy",
    "pydantic",
    "simple_module_core",
    "simple_module_db",
    "simple_module_hosting",
)


def test_entry_point_discovery_via_allowlist(tmp_path: Path) -> None:
    defaults = tmp_path / "defaults.toml"
    defaults.write_text('[curated]\nproviders = ["pagebuilder"]\n', encoding="utf-8")
    loaded = load_providers(defaults)
    assert [p.name for p in loaded] == ["pagebuilder"]
    assert loaded[0].tag == "PageBuilder"


def test_curated_commands_mounted_and_raw_preserved(pb_cli) -> None:
    cli, runner, _ = pb_cli(lambda req: httpx.Response(200, json={}))

    pages_help = runner.invoke(cli, ["page-builder", "pages", "--help"])
    assert pages_help.exit_code == 0, pages_help.output
    assert "Provider: pagebuilder" in pages_help.output
    for sub in ("list", "pull", "push", "publish"):
        assert sub in pages_help.output

    media_help = runner.invoke(cli, ["page-builder", "media", "--help"])
    assert media_help.exit_code == 0, media_help.output
    assert "Provider: pagebuilder" in media_help.output
    assert "upload" in media_help.output

    raw_help = runner.invoke(cli, ["raw", "page-builder", "--help"])
    assert raw_help.exit_code == 0, raw_help.output
    assert "Provider: pagebuilder" not in raw_help.output


def test_missing_required_operation_hides_provider(
    isolated_config: Path, tmp_path: Path, memory_keyring, schema_builder
) -> None:
    schema = tmp_path / "openapi.json"
    schema.write_text(
        json.dumps(schema_builder(drop={"page_builder_publish_page"})), encoding="utf-8"
    )
    defaults = tmp_path / "defaults.toml"
    defaults.write_text('[curated]\nproviders = ["pagebuilder"]\n', encoding="utf-8")
    whoami = {
        "id": "u1",
        "email": "a@b",
        "auth_kind": "pat",
        "scopes": None,
        "tenant_id": None,
        "roles": [],
    }
    cli = build_cli(
        "smdev",
        schema,
        defaults_path=defaults,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=whoami)),
        keyring_backend=memory_keyring,
    )
    runner = CliRunner()
    runner.invoke(cli, ["env", "add", "dev", "--url", "http://localhost:8000"])
    runner.invoke(cli, ["env", "use", "dev"])
    runner.invoke(cli, ["login", "--token-stdin"], input="tok\n")

    assert runner.invoke(cli, ["page-builder", "pages", "--help"]).exit_code != 0
    doc = runner.invoke(cli, ["doctor"])
    assert doc.exit_code == 0, doc.output
    assert "curated pagebuilder (hidden)" in doc.output
    assert "page_builder_publish_page" in doc.output


def test_non_token_operation_hides_provider(
    isolated_config: Path, tmp_path: Path, memory_keyring, schema_builder
) -> None:
    schema = tmp_path / "openapi.json"
    schema.write_text(
        json.dumps(schema_builder(non_token={"page_builder_create_upload"})),
        encoding="utf-8",
    )
    defaults = tmp_path / "defaults.toml"
    defaults.write_text('[curated]\nproviders = ["pagebuilder"]\n', encoding="utf-8")
    whoami = {
        "id": "u1",
        "email": "a@b",
        "auth_kind": "pat",
        "scopes": None,
        "tenant_id": None,
        "roles": [],
    }
    cli = build_cli(
        "smdev",
        schema,
        defaults_path=defaults,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=whoami)),
        keyring_backend=memory_keyring,
    )
    runner = CliRunner()
    runner.invoke(cli, ["env", "add", "dev", "--url", "http://localhost:8000"])
    runner.invoke(cli, ["env", "use", "dev"])
    runner.invoke(cli, ["login", "--token-stdin"], input="tok\n")

    doc = runner.invoke(cli, ["doctor"])
    assert doc.exit_code == 0, doc.output
    assert "curated pagebuilder (hidden)" in doc.output
    assert "not token-capable" in doc.output
    assert "page_builder_create_upload" in doc.output


def test_import_hygiene_no_server_packages() -> None:
    code = (
        "import json, sys, smpy_pagebuilder_remote; "
        "smpy_pagebuilder_remote.pagebuilder_provider(); "
        "print(json.dumps(sorted(sys.modules)))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    loaded = set(json.loads(result.stdout))
    offenders = [
        pkg for pkg in FORBIDDEN_IMPORTS if any(m == pkg or m.startswith(f"{pkg}.") for m in loaded)
    ]
    assert not offenders, f"server packages imported by smpy_pagebuilder_remote: {offenders}"
