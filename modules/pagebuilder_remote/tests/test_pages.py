"""Unit tests for ``page-builder pages`` curated commands."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx


def _page_summary(
    page_id: int = 1,
    slug: str = "about",
    locale: str = "en",
    title: str = "About",
    status: str = "draft",
    updated_at: str = "2026-01-10T12:00:00Z",
) -> dict[str, Any]:
    return {
        "id": page_id,
        "slug": slug,
        "locale": locale,
        "title": title,
        "status": status,
        "updated_at": updated_at,
    }


def _page_detail(draft_data: dict[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
    base = _page_summary(**kw)
    base["draft_data"] = draft_data if draft_data is not None else {"content": [], "root": {}}
    return base


def test_pages_list_filters_and_output_formats(pb_cli) -> None:
    items = [_page_summary(1, "home", "en", "Home", "published")]
    cli, runner, reqs = pb_cli(lambda req: httpx.Response(200, json={"items": items, "total": 1}))

    res = runner.invoke(
        cli,
        [
            "page-builder",
            "pages",
            "list",
            "--status",
            "published",
            "--locale",
            "en",
            "--search",
            "home",
            "--limit",
            "10",
            "--offset",
            "0",
            "-o",
            "json",
        ],
    )
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)[0]["slug"] == "home"
    params = reqs[0].url.params
    assert params["status"] == "published"
    assert params["locale"] == "en"
    assert params["search"] == "home"
    assert params["limit"] == "10"
    assert params["offset"] == "0"

    quiet = runner.invoke(cli, ["page-builder", "pages", "list", "-q"])
    assert quiet.exit_code == 0, quiet.output
    assert quiet.output.strip() == "1"


def test_pages_pull_to_file_stdout_and_errors(pb_cli, tmp_path: Path) -> None:
    draft = {
        "content": [{"type": "Heading", "props": {"id": "h1", "text": "Hello"}}],
        "root": {"props": {"title": "About"}},
    }
    en_page = _page_detail(draft, page_id=7, slug="about", locale="en", title="About")
    de_page = _page_detail(draft, page_id=8, slug="about", locale="de", title="Ueber uns")

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/pagebuilder/pages":
            loc = req.url.params.get("locale")
            rows = [p for p in (en_page, de_page) if loc is None or p["locale"] == loc]
            return httpx.Response(200, json={"items": rows, "total": len(rows)})
        if req.url.path == "/api/pagebuilder/pages/7":
            return httpx.Response(200, json=en_page)
        if req.url.path == "/api/pagebuilder/pages/8":
            return httpx.Response(200, json=de_page)
        return httpx.Response(404)

    cli, runner, _ = pb_cli(handler)

    # Ambiguous slug without --locale.
    ambig = runner.invoke(cli, ["page-builder", "pages", "pull", "about"])
    assert ambig.exit_code == 1
    assert "ambiguous" in ambig.output and "--locale" in ambig.output

    # Missing slug -> EXIT_NOT_FOUND (5).
    missing = runner.invoke(cli, ["page-builder", "pages", "pull", "nope"])
    assert missing.exit_code == 5
    assert "no page found" in missing.output

    # Write to explicit file path.
    out_file = tmp_path / "out" / "about-de.json"
    res = runner.invoke(
        cli, ["page-builder", "pages", "pull", "about", "--locale", "de", "-o", str(out_file)]
    )
    assert res.exit_code == 0, res.output
    written = json.loads(out_file.read_text(encoding="utf-8"))
    assert written == {"slug": "about", "locale": "de", "title": "Ueber uns", "draft_data": draft}

    # Write to stdout with "-".
    stdout_res = runner.invoke(
        cli, ["page-builder", "pages", "pull", "about", "--locale", "en", "-o", "-"]
    )
    assert stdout_res.exit_code == 0, stdout_res.output
    assert json.loads(stdout_res.output)["title"] == "About"


def test_pages_push_diff_dry_run_noop_and_apply(pb_cli, tmp_path: Path) -> None:
    remote_draft = {
        "content": [
            {"type": "Heading", "props": {"id": "h1", "text": "Old"}},
            {"type": "Text", "props": {"id": "t1", "body": "Keep"}},
            {"type": "Button", "props": {"id": "b1", "label": "Drop me"}},
        ],
        "root": {"props": {}},
    }
    local_draft = {
        "content": [
            {"type": "Text", "props": {"id": "t1", "body": "Keep"}},
            {"type": "Heading", "props": {"id": "h1", "text": "New"}},
            {"type": "Image", "props": {"id": "i1", "src": "/media/a.png"}},
        ],
        "root": {"props": {"theme": "dark"}},
    }
    remote_page = _page_detail(remote_draft, page_id=42, slug="about", locale="en", title="About")
    put_bodies: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/pagebuilder/pages":
            return httpx.Response(200, json={"items": [remote_page], "total": 1})
        if req.url.path == "/api/pagebuilder/pages/42" and req.method == "GET":
            return httpx.Response(200, json=remote_page)
        if req.url.path == "/api/pagebuilder/pages/42" and req.method == "PUT":
            body = json.loads(req.content)
            put_bodies.append(body)
            return httpx.Response(200, json={**remote_page, **body})
        return httpx.Response(404)

    cli, runner, _ = pb_cli(handler, protected=True)

    # No-op when unchanged.
    same_file = tmp_path / "same.json"
    same_file.write_text(
        json.dumps({"slug": "about", "locale": "en", "title": "About", "draft_data": remote_draft}),
        encoding="utf-8",
    )
    noop = runner.invoke(cli, ["page-builder", "pages", "push", str(same_file)])
    assert noop.exit_code == 0, noop.output
    assert "No changes." in noop.output
    assert put_bodies == []

    # Changed draft: --dry-run displays block diff and sends no PUT.
    diff_file = tmp_path / "changed.json"
    diff_file.write_text(
        json.dumps(
            {"slug": "about", "locale": "en", "title": "About Us", "draft_data": local_draft}
        ),
        encoding="utf-8",
    )
    dry = runner.invoke(cli, ["page-builder", "pages", "push", str(diff_file), "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert "~ title: 'About' -> 'About Us'" in dry.output
    assert "- block Button (b1)" in dry.output
    assert "+ block Image (i1)" in dry.output
    assert "~ block Heading (h1) (text)" in dry.output
    assert "~ blocks reordered" in dry.output
    assert "~ root props changed" in dry.output
    assert "PUT http://localhost:8000/api/pagebuilder/pages/42" in dry.output
    assert put_bodies == []

    # Protected env refuses without --yes.
    refused = runner.invoke(cli, ["page-builder", "pages", "push", str(diff_file)])
    assert refused.exit_code == 1
    assert "--yes" in refused.output
    assert put_bodies == []

    # With --yes sends PUT with draft_data, title, and expected_updated_at.
    ok = runner.invoke(
        cli, ["page-builder", "pages", "push", str(diff_file), "--yes", "-o", "json"]
    )
    assert ok.exit_code == 0, ok.output
    assert len(put_bodies) == 1
    assert put_bodies[0]["draft_data"] == local_draft
    assert put_bodies[0]["title"] == "About Us"
    assert put_bodies[0]["expected_updated_at"] == "2026-01-10T12:00:00Z"


def test_pages_push_raw_puck_and_validation_errors(pb_cli, tmp_path: Path) -> None:
    remote_page = _page_detail({"content": [], "root": {}}, page_id=5, slug="landing", locale="en")
    put_bodies: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/pagebuilder/pages":
            return httpx.Response(200, json={"items": [remote_page], "total": 1})
        if req.url.path == "/api/pagebuilder/pages/5" and req.method == "GET":
            return httpx.Response(200, json=remote_page)
        if req.url.path == "/api/pagebuilder/pages/5" and req.method == "PUT":
            put_bodies.append(json.loads(req.content))
            return httpx.Response(200, json=remote_page)
        return httpx.Response(404)

    cli, runner, _ = pb_cli(handler)

    # Raw Puck JSON without --slug fails cleanly.
    raw_file = tmp_path / "raw.json"
    raw_file.write_text(
        json.dumps({"content": [{"type": "Text", "props": {"id": "1"}}], "root": {}}),
        encoding="utf-8",
    )
    no_slug = runner.invoke(cli, ["page-builder", "pages", "push", str(raw_file)])
    assert no_slug.exit_code == 1
    assert "missing page slug" in no_slug.output

    # Raw Puck JSON with --slug succeeds.
    with_slug = runner.invoke(
        cli, ["page-builder", "pages", "push", str(raw_file), "--slug", "landing"]
    )
    assert with_slug.exit_code == 0, with_slug.output
    assert len(put_bodies) == 1

    # Invalid JSON & missing file.
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    assert runner.invoke(cli, ["page-builder", "pages", "push", str(bad_json)]).exit_code == 1
    assert (
        runner.invoke(cli, ["page-builder", "pages", "push", str(tmp_path / "missing.json")])
        .exit_code
        == 1
    )


def test_pages_publish_dry_run_protected_and_note(pb_cli) -> None:
    page = _page_summary(page_id=9, slug="pricing", locale="en", status="draft")
    seen: list[tuple[str, str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        seen.append((req.method, req.url.path, body))
        if req.url.path == "/api/pagebuilder/pages":
            return httpx.Response(200, json={"items": [page], "total": 1})
        if req.url.path == "/api/pagebuilder/pages/9/publish":
            return httpx.Response(200, json={**page, "status": "published"})
        return httpx.Response(404)

    cli, runner, _ = pb_cli(handler, protected=True)

    dry = runner.invoke(
        cli, ["page-builder", "pages", "publish", "pricing", "--note", "Go live", "--dry-run"]
    )
    assert dry.exit_code == 0, dry.output
    assert "POST http://localhost:8000/api/pagebuilder/pages/<id-for:pricing>/publish" in dry.output
    assert '"note": "Go live"' in dry.output
    assert seen == []

    refused = runner.invoke(cli, ["page-builder", "pages", "publish", "pricing"])
    assert refused.exit_code == 1
    assert "--yes" in refused.output

    ok = runner.invoke(
        cli,
        ["page-builder", "pages", "publish", "pricing", "--note", "Go live", "--yes", "-o", "json"],
    )
    assert ok.exit_code == 0, ok.output
    assert json.loads(ok.stdout)["status"] == "published"
    post_req = [entry for entry in seen if entry[0] == "POST"]
    assert post_req == [
        (
            "POST",
            "/api/pagebuilder/pages/9/publish",
            {"note": "Go live", "expected_updated_at": "2026-01-10T12:00:00Z"},
        )
    ]
