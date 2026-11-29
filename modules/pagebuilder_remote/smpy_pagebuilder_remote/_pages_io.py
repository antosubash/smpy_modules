"""Slug resolution and draft JSON file I/O for PageBuilder CLI commands."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import click
from simple_module_remote.commands.runtime import CliError
from simple_module_remote.curated.provider import CuratedContext
from simple_module_remote.http.errors import EXIT_NOT_FOUND
from simple_module_remote.output.reasons import os_reason

__all__ = [
    "LocalDraft",
    "build_pull_payload",
    "load_draft_file",
    "resolve_page_by_slug",
    "write_draft_json",
]


@dataclass(frozen=True)
class LocalDraft:
    """Parsed local draft JSON ready to diff and push."""

    slug: str
    locale: str | None
    title: str | None
    draft_data: dict[str, Any]


def resolve_page_by_slug(
    click_ctx: click.Context,
    cctx: CuratedContext,
    run_ctx: Any,
    client: Any,
    slug: str,
    *,
    locale: str | None = None,
) -> dict[str, Any]:
    """Resolve a PageBuilder page summary by ``slug`` (and optional ``locale``)."""
    norm_locale = locale.strip().lower() if locale is not None else None
    params = {"locale": norm_locale} if norm_locale is not None else None
    data = cctx.send(click_ctx, run_ctx, client, "GET", "/api/pagebuilder/pages", params=params)
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise CliError("unexpected response from /api/pagebuilder/pages")
    matches = [
        p
        for p in items
        if isinstance(p, dict)
        and p.get("slug") == slug
        and (
            norm_locale is None
            or (isinstance(p.get("locale"), str) and p["locale"].strip().lower() == norm_locale)
        )
    ]
    if not matches:
        suffix = f" in locale {locale!r}" if locale is not None else ""
        raise CliError(f"no page found with slug {slug!r}{suffix}", code=EXIT_NOT_FOUND)
    if len(matches) > 1:
        locales = ", ".join(sorted(str(m.get("locale") or "?") for m in matches))
        raise CliError(
            f"ambiguous slug {slug!r}: found in locales {locales}; pass --locale to select one"
        )
    return matches[0]


def build_pull_payload(detail: dict[str, Any]) -> dict[str, Any]:
    """Extract the portable draft JSON structure from a ``PageDetail`` response."""
    draft_data = detail.get("draft_data")
    return {
        "slug": detail.get("slug", ""),
        "locale": detail.get("locale", ""),
        "title": detail.get("title", ""),
        "draft_data": draft_data if isinstance(draft_data, dict) else {},
    }


def write_draft_json(dest: str, payload: dict[str, Any], run_ctx: Any) -> None:
    """Write ``payload`` as indented JSON to stdout (``-``) or atomically to ``dest``."""
    rendered = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if dest == "-":
        run_ctx.stdout.write(rendered)
        return
    path = Path(dest)
    content = rendered.encode("utf-8")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".smr-pb-")
    except OSError as exc:
        raise CliError(f"cannot write {path}: {os_reason(exc)}") from None
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        tmp.replace(path)
    except OSError as exc:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise CliError(f"cannot write {path}: {os_reason(exc)}") from None


def load_draft_file(
    source: str,
    *,
    slug_override: str | None = None,
    locale_override: str | None = None,
) -> LocalDraft:
    """Read and validate a local draft JSON file (or ``-`` for stdin)."""
    try:
        raw = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
    except OSError as exc:
        raise CliError(f"cannot read {source}: {os_reason(exc)}") from None
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise CliError(f"invalid JSON in {source}: {exc}") from None
    if not isinstance(data, dict):
        raise CliError(f"{source}: expected a JSON object")

    title: str | None = None
    if "draft_data" in data:
        draft_data = data["draft_data"]
        if not isinstance(draft_data, dict):
            raise CliError(f"{source}: 'draft_data' must be a JSON object")
        slug_val = slug_override or data.get("slug")
        locale_val = locale_override if locale_override is not None else data.get("locale")
        raw_title = data.get("title")
        if raw_title is not None:
            if not isinstance(raw_title, str) or not raw_title.strip():
                raise CliError(f"{source}: 'title' must be a non-empty string")
            title = raw_title
    elif "content" in data or "root" in data:
        draft_data = data
        slug_val = slug_override
        locale_val = locale_override
    else:
        raise CliError(
            f"{source}: expected a JSON object with 'draft_data' or Puck 'content'/'root'"
        )

    if not isinstance(slug_val, str) or not slug_val.strip():
        raise CliError(f"{source}: missing page slug; include 'slug' in the file or pass --slug")
    if locale_val is not None and (not isinstance(locale_val, str) or not locale_val.strip()):
        raise CliError(f"{source}: 'locale' must be a non-empty string")

    return LocalDraft(
        slug=slug_val.strip(),
        locale=locale_val.strip() if isinstance(locale_val, str) else None,
        title=title,
        draft_data=draft_data,
    )
