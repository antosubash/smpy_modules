"""Edge-case regression tests for pagebuilder_remote pages commands."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx


def _null_updated_page(
    *, page_id: int = 1, slug: str = "home", locale: str = "en", title: str = "Home"
) -> tuple[dict[str, Any], dict[str, Any]]:
    summary: dict[str, Any] = {
        "id": page_id,
        "slug": slug,
        "locale": locale,
        "title": title,
        "status": "draft",
        "updated_at": None,
    }
    detail = {**summary, "draft_data": {"root": {"props": {"title": title}}, "content": []}}
    return summary, detail


def test_push_sends_null_expected_updated_at_for_newly_created_page(
    pb_cli, tmp_path: Path
) -> None:
    summary, detail = _null_updated_page()
    draft_file = tmp_path / "home.json"
    draft_file.write_text(
        json.dumps(
            {
                "slug": "home",
                "locale": "en",
                "title": "Home",
                "draft_data": {
                    "root": {"props": {"title": "Home"}},
                    "content": [{"type": "Hero", "props": {"id": "h1", "heading": "Updated"}}],
                },
            }
        ),
        encoding="utf-8",
    )
    seen_put: list[dict[str, Any]] = []
    page_path = f"/api/pagebuilder/pages/{summary['id']}"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/pagebuilder/pages":
            return httpx.Response(200, json={"items": [summary], "total": 1})
        if request.method == "GET" and request.url.path == page_path:
            return httpx.Response(200, json=detail)
        if request.method == "PUT" and request.url.path == page_path:
            body = json.loads(request.content.decode("utf-8"))
            seen_put.append(body)
            return httpx.Response(200, json={**detail, "draft_data": body["draft_data"]})
        raise AssertionError(f"unexpected {request.method} {request.url}")

    cli, runner, _reqs = pb_cli(handler)
    res = runner.invoke(cli, ["page-builder", "pages", "push", str(draft_file)])
    assert res.exit_code == 0, res.output
    assert len(seen_put) == 1
    assert "expected_updated_at" in seen_put[0]
    assert seen_put[0]["expected_updated_at"] is None


def test_publish_sends_null_expected_updated_at_for_newly_created_page(pb_cli) -> None:
    summary, detail = _null_updated_page()
    seen_post: list[dict[str, Any]] = []
    publish_path = f"/api/pagebuilder/pages/{summary['id']}/publish"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/pagebuilder/pages":
            return httpx.Response(200, json={"items": [summary], "total": 1})
        if request.method == "POST" and request.url.path == publish_path:
            body = json.loads(request.content.decode("utf-8"))
            seen_post.append(body)
            return httpx.Response(200, json={**detail, "status": "published"})
        raise AssertionError(f"unexpected {request.method} {request.url}")

    cli, runner, _reqs = pb_cli(handler)
    res = runner.invoke(cli, ["page-builder", "pages", "publish", "home"])
    assert res.exit_code == 0, res.output
    assert len(seen_post) == 1
    assert "expected_updated_at" in seen_post[0]
    assert seen_post[0]["expected_updated_at"] is None


def test_mixed_case_locale_matches_normalized_server_rows(pb_cli, tmp_path: Path) -> None:
    de_summary, de_detail = _null_updated_page(page_id=99, locale="de")
    out_file = tmp_path / "home-de.json"
    seen_queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/pagebuilder/pages":
            seen_queries.append(request.url.params.get("locale", ""))
            return httpx.Response(200, json={"items": [de_summary], "total": 1})
        if request.method == "GET" and request.url.path == "/api/pagebuilder/pages/99":
            return httpx.Response(200, json=de_detail)
        raise AssertionError(f"unexpected {request.method} {request.url}")

    cli, runner, _reqs = pb_cli(handler)
    res = runner.invoke(
        cli, ["page-builder", "pages", "pull", "home", "--locale", "DE", "--out", str(out_file)]
    )
    assert res.exit_code == 0, res.output
    assert seen_queries == ["de"]
    saved = json.loads(out_file.read_text(encoding="utf-8"))
    assert saved["locale"] == "de"
