"""Extract and re-apply translatable prose fields from a news article draft.

Covers the article headline (``title``), SEO description / excerpt
(``meta_description``), and translatable prose props inside ``draft_data``
blocks, while leaving links, media URLs, code snippets, chart data, block IDs,
and non-prose props untouched.
"""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

PathSegment = str | int
FieldPath = list[PathSegment]

_DENYLIST_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"href$", re.IGNORECASE),
    re.compile(r"url$", re.IGNORECASE),
    re.compile(r"src$", re.IGNORECASE),
    re.compile(r"colou?r$", re.IGNORECASE),
    re.compile(r"bg$", re.IGNORECASE),
    re.compile(r"^id$", re.IGNORECASE),
    re.compile(r"^srcset$", re.IGNORECASE),
    re.compile(r"^sizes$", re.IGNORECASE),
    re.compile(r"(^|[a-z])(width|height)$", re.IGNORECASE),
    re.compile(r"^html$", re.IGNORECASE),
    re.compile(r"Id$"),
    re.compile(r"^image\d+$", re.IGNORECASE),
)

# Explicit allowlist of translatable prose props across news article blocks.
# Excludes technical/non-prose fields such as `code`, `language`, `poster`,
# `url`, `series`, `images` (URL lists), `level`, `tone`, `lead`, `category`.
TRANSLATABLE_PROP_KEYS: frozenset[str] = frozenset(
    {
        "afterLabel",
        "alt",
        "answer",
        "attribution",
        "beforeLabel",
        "caption",
        "credit",
        "description",
        "heading",
        "items",
        "label",
        "note",
        "question",
        "rows",
        "subtitle",
        "summary",
        "text",
        "title",
    }
)

# Block types whose props carry no translatable prose.
_SKIP_BLOCK_TYPES: frozenset[str] = frozenset({"Divider", "Embed"})
_BLOCK_SKIP_KEYS: dict[str, frozenset[str]] = {
    "Chart": frozenset({"series"}),
    "Code": frozenset({"code", "language"}),
    "Gallery": frozenset({"images"}),
    "Audio": frozenset({"poster", "url"}),
    "Video": frozenset({"poster", "url"}),
}


@dataclass(frozen=True)
class ExtractedArticleDraft:
    """Extracted translatable strings with parallel stable paths."""

    strings: list[str]
    paths: list[FieldPath]


def is_translatable_prop_key(key: str, *, block_type: str | None = None) -> bool:
    """Return True iff ``key`` names a translatable prose field for ``block_type``."""
    if block_type and key in _BLOCK_SKIP_KEYS.get(block_type, ()):
        return False
    if key not in TRANSLATABLE_PROP_KEYS:
        return False
    return not any(pattern.search(key) for pattern in _DENYLIST_PATTERNS)


def _is_block(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get("type"), str)
        and isinstance(value.get("props"), dict)
    )


def _visit_fields(
    container: dict[str, Any],
    base_path: FieldPath,
    strings: list[str],
    paths: list[FieldPath],
    *,
    block_type: str | None = None,
) -> None:
    for key, value in container.items():
        if isinstance(value, str):
            if value.strip() and is_translatable_prop_key(key, block_type=block_type):
                strings.append(value)
                paths.append([*base_path, key])
        elif isinstance(value, list):
            for idx, item in enumerate(value):
                if _is_block(item):
                    _visit_block(item, [*base_path, key, idx], strings, paths)
                elif isinstance(item, dict):
                    _visit_fields(
                        item,
                        [*base_path, key, idx],
                        strings,
                        paths,
                        block_type=block_type,
                    )
        elif isinstance(value, dict):
            if _is_block(value):
                _visit_block(value, [*base_path, key], strings, paths)
            else:
                _visit_fields(value, [*base_path, key], strings, paths, block_type=block_type)


def _visit_block(
    block: Any,
    block_path: FieldPath,
    strings: list[str],
    paths: list[FieldPath],
) -> None:
    if not isinstance(block, dict):
        return
    block_type = block.get("type") if isinstance(block.get("type"), str) else None
    if block_type in _SKIP_BLOCK_TYPES:
        return
    props = block.get("props")
    if not isinstance(props, dict):
        return
    _visit_fields(props, [*block_path, "props"], strings, paths, block_type=block_type)


def extract_article_draft(
    *,
    title: str,
    meta_description: str | None,
    draft_data: dict[str, Any] | None,
) -> ExtractedArticleDraft:
    """Extract headline, SEO description, and body block prose from an article draft."""
    strings: list[str] = []
    paths: list[FieldPath] = []

    if isinstance(title, str) and title.strip():
        strings.append(title)
        paths.append(["article", "title"])
    if isinstance(meta_description, str) and meta_description.strip():
        strings.append(meta_description)
        paths.append(["article", "meta_description"])

    if not isinstance(draft_data, dict):
        return ExtractedArticleDraft(strings=strings, paths=paths)

    content = draft_data.get("content")
    if isinstance(content, list):
        for idx, block in enumerate(content):
            _visit_block(block, ["draft_data", "content", idx], strings, paths)

    zones = draft_data.get("zones")
    if isinstance(zones, dict):
        for zone_key, zone_blocks in zones.items():
            if not isinstance(zone_blocks, list):
                continue
            for idx, block in enumerate(zone_blocks):
                _visit_block(block, ["draft_data", "zones", zone_key, idx], strings, paths)

    return ExtractedArticleDraft(strings=strings, paths=paths)


def _set_at_path(target: Any, path: FieldPath, value: str) -> None:
    if not path:
        return
    current = target
    for segment in path[:-1]:
        if (isinstance(current, dict) and isinstance(segment, str) and segment in current) or (
            isinstance(current, list)
            and isinstance(segment, int)
            and 0 <= segment < len(current)
        ):
            current = current[segment]
        else:
            return
    last = path[-1]
    if (isinstance(current, dict) and isinstance(last, str)) or (
        isinstance(current, list) and isinstance(last, int) and 0 <= last < len(current)
    ):
        current[last] = value


def apply_article_draft(
    base_snapshot: dict[str, Any],
    paths: list[FieldPath],
    translations: list[str | None],
) -> dict[str, Any]:
    """Return a deep copy of ``base_snapshot`` with ``translations`` written at ``paths``."""
    result: dict[str, Any] = deepcopy(base_snapshot)
    for idx, path in enumerate(paths):
        if idx >= len(translations):
            break
        translated = translations[idx]
        if translated is None or not path:
            continue
        if path[0] == "article" and len(path) == 2 and isinstance(path[1], str):
            result[path[1]] = translated
        elif path[0] == "draft_data":
            _set_at_path(result.get("draft_data"), path[1:], translated)
    return result
