"""Curated ``pages`` commands for PageBuilder (list, pull, push, publish)."""

from __future__ import annotations

from typing import Any

import click
from simple_module_remote.commands.runtime import CliError
from simple_module_remote.curated.provider import (
    CuratedContext,
    mutation_options,
    output_options,
    safe_segment,
)
from simple_module_remote.generate.emit import say

from smpy_pagebuilder_remote._diff import compute_draft_diff, format_draft_diff
from smpy_pagebuilder_remote._pages_io import (
    build_pull_payload,
    load_draft_file,
    resolve_page_by_slug,
    write_draft_json,
)

__all__ = ["register_pages"]


def _render_kw(
    ctx: click.Context, cctx: CuratedContext, run_ctx: Any, data: Any, kw: dict[str, Any]
) -> None:
    cctx.render(
        ctx,
        run_ctx,
        data,
        output=kw.get("output"),
        columns=kw.get("columns"),
        quiet=bool(kw.get("quiet")),
    )


def _page_id_segment(page: dict[str, Any]) -> str:
    raw_id = page.get("id")
    if raw_id is None:
        raise CliError("page response did not include an 'id'")
    return safe_segment(str(raw_id), "page id")


def register_pages(parent: click.Group, cctx: CuratedContext) -> None:
    """Attach the ``pages`` command subgroup to ``parent``."""

    @parent.group("pages", help="Manage PageBuilder pages (list, pull, push, publish).")
    def pages_group() -> None:
        pass

    @pages_group.command("list", help="List PageBuilder pages.")
    @click.option("--status", "status_filter", default=None, help="Filter by page status.")
    @click.option("--locale", default=None, help="Filter by content locale.")
    @click.option("--search", default=None, help="Filter by title or slug.")
    @click.option("--limit", type=int, default=None, help="Maximum number of pages to return.")
    @click.option("--offset", type=int, default=None, help="Number of pages to skip.")
    @output_options
    @click.pass_context
    def list_pages(ctx: click.Context, **kw: Any) -> None:
        params: dict[str, Any] = {}
        for opt, param in (
            ("status_filter", "status"),
            ("locale", "locale"),
            ("search", "search"),
            ("limit", "limit"),
            ("offset", "offset"),
        ):
            if kw[opt] is not None:
                params[param] = kw[opt]
        run_ctx = cctx.run_context()
        data = cctx.call(ctx, "GET", "/api/pagebuilder/pages", params=params or None)
        rows = data.get("items", data) if isinstance(data, dict) else data
        _render_kw(ctx, cctx, run_ctx, rows, kw)

    @pages_group.command("pull", help="Fetch a page's draft JSON by slug.")
    @click.argument("slug")
    @click.option("--locale", default=None, help="Content locale (required if slug is ambiguous).")
    @click.option(
        "-o",
        "--out",
        default=None,
        help="Destination path (default: <slug>.json; '-' for stdout).",
    )
    @click.pass_context
    def pull_page(ctx: click.Context, slug: str, locale: str | None, out: str | None) -> None:
        run_ctx = cctx.run_context()
        with cctx.open_client(run_ctx) as client:
            summary = resolve_page_by_slug(ctx, cctx, run_ctx, client, slug, locale=locale)
            page_id = _page_id_segment(summary)
            detail = cctx.send(ctx, run_ctx, client, "GET", f"/api/pagebuilder/pages/{page_id}")
        if not isinstance(detail, dict):
            raise CliError("unexpected response from /api/pagebuilder/pages/{page_id}")
        dest = out if out is not None else f"{slug}.json"
        write_draft_json(dest, build_pull_payload(detail), run_ctx)
        if dest != "-":
            say(run_ctx, f"wrote {dest}")

    @pages_group.command("push", help="Diff and push a local draft JSON file to PageBuilder.")
    @click.argument("file")
    @click.option("--slug", default=None, help="Override or supply the target page slug.")
    @click.option("--locale", default=None, help="Override or supply the target content locale.")
    @mutation_options
    @output_options
    @click.pass_context
    def push_page(
        ctx: click.Context,
        file: str,
        slug: str | None,
        locale: str | None,
        **kw: Any,
    ) -> None:
        local = load_draft_file(file, slug_override=slug, locale_override=locale)
        run_ctx = cctx.run_context()
        with cctx.open_client(run_ctx) as client:
            summary = resolve_page_by_slug(
                ctx, cctx, run_ctx, client, local.slug, locale=local.locale
            )
            page_id = _page_id_segment(summary)
            path = f"/api/pagebuilder/pages/{page_id}"
            remote = cctx.send(ctx, run_ctx, client, "GET", path)
            if not isinstance(remote, dict):
                raise CliError(f"unexpected response from {path}")

            remote_draft = remote.get("draft_data")
            remote_dict = remote_draft if isinstance(remote_draft, dict) else {}
            diff = compute_draft_diff(
                remote_dict,
                local.draft_data,
                remote_title=remote.get("title"),
                local_title=local.title,
            )
            for line in format_draft_diff(diff):
                say(run_ctx, line)

            if not diff.has_changes:
                return

            body: dict[str, Any] = {"draft_data": local.draft_data}
            if diff.title_change is not None and local.title is not None:
                body["title"] = local.title
            if isinstance(remote.get("updated_at"), str) and remote["updated_at"]:
                body["expected_updated_at"] = remote["updated_at"]

            if kw["dry_run"]:
                cctx.dry_run_line(run_ctx, "PUT", path, json_body=body)
                return

            cctx.confirm(run_ctx, method="PUT", path=path, yes=kw["yes"], mutation=True)
            cctx.banner(run_ctx)
            updated = cctx.send(ctx, run_ctx, client, "PUT", path, json_body=body)
        _render_kw(ctx, cctx, run_ctx, updated, kw)

    @pages_group.command("publish", help="Publish a PageBuilder page by slug.")
    @click.argument("slug")
    @click.option("--locale", default=None, help="Content locale (required if slug is ambiguous).")
    @click.option("--note", default=None, help="Optional revision note recorded on publish.")
    @mutation_options
    @output_options
    @click.pass_context
    def publish_page(
        ctx: click.Context,
        slug: str,
        locale: str | None,
        note: str | None,
        **kw: Any,
    ) -> None:
        body: dict[str, Any] = {"note": note} if note is not None else {}
        run_ctx = cctx.run_context()
        if kw["dry_run"]:
            cctx.dry_run_line(
                run_ctx, "POST", f"/api/pagebuilder/pages/<id-for:{slug}>/publish", json_body=body
            )
            return
        with cctx.open_client(run_ctx) as client:
            summary = resolve_page_by_slug(ctx, cctx, run_ctx, client, slug, locale=locale)
            page_id = _page_id_segment(summary)
            path = f"/api/pagebuilder/pages/{page_id}/publish"
            if isinstance(summary.get("updated_at"), str) and summary["updated_at"]:
                body = {**body, "expected_updated_at": summary["updated_at"]}
            cctx.confirm(run_ctx, method="POST", path=path, yes=kw["yes"], mutation=True)
            cctx.banner(run_ctx)
            published = cctx.send(ctx, run_ctx, client, "POST", path, json_body=body)
        _render_kw(ctx, cctx, run_ctx, published, kw)
