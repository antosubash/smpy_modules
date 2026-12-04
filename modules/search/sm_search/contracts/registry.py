"""Startup-order-independent app-scoped registry of ``SearchSource`` instances."""

from __future__ import annotations

import re
from typing import Final

from fastapi import FastAPI

from sm_search.contracts.types import SearchSource

_STATE_ATTR: Final = "sm_search_sources"
_SOURCE_ID_RE: Final = re.compile(r"^[a-z][a-z0-9_-]{0,46}[a-z0-9]$")
_process_sources: dict[str, SearchSource] = {}


def _sources_map(app: FastAPI) -> dict[str, SearchSource]:
    sources = getattr(app.state, _STATE_ATTR, None)
    if not isinstance(sources, dict):
        sources = {}
        setattr(app.state, _STATE_ATTR, sources)
    return sources


def register_search_source(
    app: FastAPI,
    source: SearchSource,
    *,
    replace: bool = True,
) -> None:
    """Register a :class:`SearchSource` on ``app.state`` regardless of startup order."""
    if not _SOURCE_ID_RE.fullmatch(source.id):
        raise ValueError(
            f"Invalid search source id {source.id!r}: must match {_SOURCE_ID_RE.pattern!r}."
        )
    sources = _sources_map(app)
    if source.id in sources and not replace:
        raise ValueError(f"Search source {source.id!r} is already registered.")
    sources[source.id] = source
    _process_sources[source.id] = source


def list_search_sources(app: FastAPI) -> tuple[SearchSource, ...]:
    """Return all registered :class:`SearchSource` instances in registration order."""
    sources = getattr(app.state, _STATE_ATTR, None)
    if not isinstance(sources, dict):
        return ()
    return tuple(sources.values())


def get_search_source(app: FastAPI, source_id: str) -> SearchSource | None:
    """Look up a registered :class:`SearchSource` by ``source_id``."""
    sources = getattr(app.state, _STATE_ATTR, None)
    if not isinstance(sources, dict):
        return None
    return sources.get(source_id)


def clear_search_sources(app: FastAPI) -> None:
    """Remove all registered :class:`SearchSource` instances from ``app`` (test helper)."""
    if hasattr(app.state, _STATE_ATTR):
        setattr(app.state, _STATE_ATTR, {})


def list_process_search_sources() -> dict[str, SearchSource]:
    """Return process-level registered sources (for background workers without ``app``)."""
    return dict(_process_sources)


def clear_process_search_sources() -> None:
    """Clear process-level registered sources (test helper)."""
    _process_sources.clear()
