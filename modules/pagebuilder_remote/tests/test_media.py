"""Unit tests for ``page-builder media upload`` curated command."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx


def test_media_upload_multipart_and_metadata(pb_cli, tmp_path: Path) -> None:
    image = tmp_path / "hero.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nfake-png-bytes")
    seen_uploads: list[tuple[str, bytes]] = []
    seen_puts: list[dict[str, Any]] = []

    base_asset = {
        "id": 15,
        "filename": "abc-hero.png",
        "original_filename": "hero.png",
        "content_type": "image/png",
        "size_bytes": len(image.read_bytes()),
        "url": "/media/pagebuilder/default/abc-hero.png",
        "folder": "heroes",
        "alt_text": "",
        "caption": "",
        "credit": "",
    }

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/api/pagebuilder/uploads":
            seen_uploads.append((req.headers.get("content-type", ""), req.content))
            return httpx.Response(201, json=base_asset)
        if req.method == "PUT" and req.url.path == "/api/pagebuilder/uploads/15":
            patch = json.loads(req.content)
            seen_puts.append(patch)
            return httpx.Response(
                200,
                json={"asset": {**base_asset, **patch}, "used_in": [], "used_in_total": 0},
            )
        return httpx.Response(404)

    cli, runner, _ = pb_cli(handler)

    res = runner.invoke(
        cli,
        [
            "page-builder",
            "media",
            "upload",
            str(image),
            "--folder",
            "heroes",
            "--alt-text",
            "Hero banner",
            "--caption",
            "Homepage hero",
            "--credit",
            "Photo Team",
            "-o",
            "json",
        ],
    )
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert out["id"] == 15
    assert out["alt_text"] == "Hero banner"
    assert out["caption"] == "Homepage hero"
    assert out["credit"] == "Photo Team"

    assert len(seen_uploads) == 1
    ctype, raw = seen_uploads[0]
    assert "multipart/form-data" in ctype
    assert b'filename="hero.png"' in raw
    assert b"fake-png-bytes" in raw
    assert b"heroes" in raw
    assert seen_puts == [
        {"alt_text": "Hero banner", "caption": "Homepage hero", "credit": "Photo Team"}
    ]


def test_media_upload_dry_run_protected_and_errors(pb_cli, tmp_path: Path) -> None:
    image = tmp_path / "photo.jpg"
    image.write_bytes(b"\xff\xd8\xff\xe0fake-jpg")

    cli, runner, reqs = pb_cli(
        lambda req: httpx.Response(201, json={"id": 22, "filename": "photo.jpg"}),
        protected=True,
    )

    dry = runner.invoke(
        cli,
        ["page-builder", "media", "upload", str(image), "--folder", "blog", "--dry-run"],
    )
    assert dry.exit_code == 0, dry.output
    assert "POST http://localhost:8000/api/pagebuilder/uploads" in dry.output
    assert '"file": "photo.jpg"' in dry.output
    assert '"folder": "blog"' in dry.output
    assert reqs == []

    refused = runner.invoke(cli, ["page-builder", "media", "upload", str(image)])
    assert refused.exit_code == 1
    assert "--yes" in refused.output
    assert reqs == []

    ok = runner.invoke(cli, ["page-builder", "media", "upload", str(image), "--yes", "-q"])
    assert ok.exit_code == 0, ok.output
    assert ok.stdout.strip() == "22"
    assert len(reqs) == 1

    missing = runner.invoke(
        cli, ["page-builder", "media", "upload", str(tmp_path / "missing.png"), "--yes"]
    )
    assert missing.exit_code == 1
    assert "file not found" in missing.output


def test_media_upload_propagates_server_error(pb_cli, tmp_path: Path) -> None:
    bad = tmp_path / "bad.bin"
    bad.write_bytes(b"not-an-image")
    cli, runner, _ = pb_cli(
        lambda req: httpx.Response(422, json={"detail": "unsupported media type"})
    )

    res = runner.invoke(cli, ["page-builder", "media", "upload", str(bad)])
    assert res.exit_code != 0
    assert "unsupported media type" in res.output
