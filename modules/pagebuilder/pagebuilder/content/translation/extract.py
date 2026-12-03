"""Extract and re-apply translatable prose fields from a pagebuilder draft.

Mirrors ``pagebuilder/ui/translation/extract.ts`` and ``apply.ts`` on the server
so background translation jobs touch only human-readable prose (page title, SEO
metadata, and block copy) while leaving links, media URLs, block IDs, layout
enums, and non-prose props untouched.
"""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

PathSegment = str | int
FieldPath = list[PathSegment]

# Key-based denylist mirroring `translatable-fields.ts`.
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

# Explicit allowlist of prose field names across built-in and extension Puck blocks.
# Using an allowlist + denylist guarantees layout/enum/technical props (align,
# level, gap, columns, variant, size, theme, icon, email, phone, date, etc.)
# are never sent to a translator.
TRANSLATABLE_PROP_KEYS: frozenset[str] = frozenset(
    {
        "alt",
        "answer",
        "author",
        "body",
        "bulletList",
        "buttonLabel",
        "buttonText",
        "caption",
        "cardLinkLabel",
        "content",
        "ctaLabel",
        "ctaText",
        "datePill",
        "description",
        "emailLabel",
        "emailPlaceholder",
        "enquiryLabel",
        "enquiryOptions",
        "eyebrow",
        "footnote",
        "greeting",
        "headers",
        "heading",
        "headline",
        "iconAlt",
        "image1Alt",
        "image2Alt",
        "imageAlt",
        "imageTag",
        "intro",
        "items",
        "label",
        "lead",
        "linkLabel",
        "linkText",
        "logoAlt",
        "marker",
        "message",
        "messageLabel",
        "messagePlaceholder",
        "meta",
        "name",
        "nameLabel",
        "namePlaceholder",
        "note",
        "orgLabel",
        "orgPlaceholder",
        "placeholder",
        "primaryLabel",
        "privacyText",
        "question",
        "quote",
        "role",
        "rows",
        "secondaryCtaText",
        "secondaryLabel",
        "signature",
        "signedInLabel",
        "source",
        "subheading",
        "subheadline",
        "submitLabel",
        "subtext",
        "subtitle",
        "successBody",
        "successTitle",
        "summary",
        "tag",
        "termsLabel",
        "text",
        "title",
        "viewAllLabel",
    }
)


@dataclass(frozen=True)
class ExtractedDraft:
    """Extracted translatable strings with parallel stable paths."""

    strings: list[str]
    paths: list[FieldPath]


def is_translatable_prop_key(key: str) -> bool:
    """Return True iff ``key`` names a translatable prose field."""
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
) -> None:
    for key, value in container.items():
        if isinstance(value, str):
            if value.strip() and is_translatable_prop_key(key):
                strings.append(value)
                paths.append([*base_path, key])
        elif isinstance(value, list):
            for idx, item in enumerate(value):
                if _is_block(item):
                    _visit_block(item, [*base_path, key, idx], strings, paths)
                elif isinstance(item, dict):
                    _visit_fields(item, [*base_path, key, idx], strings, paths)
        elif isinstance(value, dict):
            if _is_block(value):
                _visit_block(value, [*base_path, key], strings, paths)
            else:
                _visit_fields(value, [*base_path, key], strings, paths)


def _visit_block(
    block: Any,
    block_path: FieldPath,
    strings: list[str],
    paths: list[FieldPath],
) -> None:
    if not isinstance(block, dict):
        return
    props = block.get("props")
    if not isinstance(props, dict):
        return
    _visit_fields(props, [*block_path, "props"], strings, paths)


def extract_page_draft(
    *,
    title: str,
    meta_title: str | None,
    meta_description: str | None,
    draft_data: dict[str, Any] | None,
) -> ExtractedDraft:
    """Extract all translatable prose from page metadata and Puck ``draft_data``."""
    strings: list[str] = []
    paths: list[FieldPath] = []

    if isinstance(title, str) and title.strip():
        strings.append(title)
        paths.append(["page", "title"])
    if isinstance(meta_title, str) and meta_title.strip():
        strings.append(meta_title)
        paths.append(["page", "meta_title"])
    if isinstance(meta_description, str) and meta_description.strip():
        strings.append(meta_description)
        paths.append(["page", "meta_description"])

    if not isinstance(draft_data, dict):
        return ExtractedDraft(strings=strings, paths=paths)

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

    root = draft_data.get("root")
    if isinstance(root, dict):
        if isinstance(root.get("props"), dict):
            _visit_block(root, ["draft_data", "root"], strings, paths)
        else:
            _visit_fields(root, ["draft_data", "root"], strings, paths)

    return ExtractedDraft(strings=strings, paths=paths)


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


def apply_page_draft(
    base_snapshot: dict[str, Any],
    paths: list[FieldPath],
    translations: list[str | None],
) -> dict[str, Any]:
    """Return a deep copy of ``base_snapshot`` with ``translations`` written at ``paths``.

    Any ``None`` or missing translation leaves the original copy intact.
    """
    result: dict[str, Any] = deepcopy(base_snapshot)
    for idx, path in enumerate(paths):
        if idx >= len(translations):
            break
        translated = translations[idx]
        if translated is None or not path:
            continue
        if path[0] == "page" and len(path) == 2 and isinstance(path[1], str):
            result[path[1]] = translated
        elif path[0] == "draft_data":
            _set_at_path(result.get("draft_data"), path[1:], translated)
    return result
