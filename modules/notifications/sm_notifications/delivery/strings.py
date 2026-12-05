"""Server-side strings for the notification emails, from the module's own catalogue.

The worker has no ``I18nRegistry``, so the strings come straight from
``locales/<locale>.json`` (the ``email`` section), as events' reminder mail
reads them. A key a locale lacks falls back to English, and a missing key to
itself, so a gap is visible, not an error.
"""

from __future__ import annotations

import importlib.resources
import json
from functools import cache
from typing import Any, Final

from sm_notifications.core import constants

__all__ = ["FALLBACK", "catalogue_locale", "text"]

FALLBACK: Final = "en"
_SECTION: Final = "email"


def _flatten(tree: dict[str, Any], prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in tree.items():
        if isinstance(value, dict):
            out.update(_flatten(value, f"{prefix}{key}."))
        else:
            out[f"{prefix}{key}"] = str(value)
    return out


@cache
def _catalogue(locale: str) -> dict[str, str]:
    path = importlib.resources.files(constants.PACKAGE) / "locales" / f"{locale}.json"
    try:
        return _flatten(json.loads(path.read_text(encoding="utf-8")))
    except (FileNotFoundError, ValueError):
        return {}


def catalogue_locale(candidate: str | None) -> str:
    """``candidate`` (or its primary subtag) when a catalogue ships for it, else English."""
    if isinstance(candidate, str):
        lowered = candidate.strip().lower()
        for tag in (lowered, lowered.split("-")[0]):
            if tag.replace("-", "").isalnum() and _catalogue(tag):
                return tag
    return FALLBACK


def text(key: str, locale: str | None, **params: Any) -> str:
    """``email.<key>`` in ``locale``, else English."""
    full = f"{_SECTION}.{key}"
    template = _catalogue(locale or FALLBACK).get(full) or _catalogue(FALLBACK).get(full, full)
    return template.format_map(params)
