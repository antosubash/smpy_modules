"""Startup-order-independent app-scoped registry of ``SearchSource`` instances."""

from __future__ import annotations

import importlib.metadata
import logging
import re
from typing import Final

from fastapi import FastAPI

from sm_search.contracts.types import SearchSource

logger = logging.getLogger(__name__)
_STATE_ATTR: Final = "sm_search_sources"
_SOURCE_ID_RE: Final = re.compile(r"^[a-z][a-z0-9_-]{0,46}[a-z0-9]$")
_SOURCES_ENTRY_POINT_GROUP: Final = "simple_module_search.sources"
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


def _collect_sources(obj: object, out: dict[str, SearchSource]) -> None:
    items = obj if isinstance(obj, (list, tuple)) else [obj]
    for item in items:
        if isinstance(item, SearchSource):
            out[item.id] = item


def discover_worker_search_sources() -> dict[str, SearchSource]:
    """Return process sources, lazily discovering entry-point and module sources in workers."""
    if _process_sources:
        return dict(_process_sources)

    discovered: dict[str, SearchSource] = {}
    for ep in importlib.metadata.entry_points(group=_SOURCES_ENTRY_POINT_GROUP):
        try:
            loaded = ep.load()
            result = loaded() if callable(loaded) else loaded
            _collect_sources(result, discovered)
        except Exception as exc:
            logger.warning("search: failed loading source entry point %s (%s)", ep.name, exc)

    if not discovered:
        try:
            from simple_module_core.modules.discovery import discover_modules

            stub_app = FastAPI()
            for mod in discover_modules(strict=False):
                hook = getattr(mod, "register_search_sources", None)
                if callable(hook):
                    try:
                        hook(stub_app)
                    except Exception as exc:
                        logger.warning(
                            "search: failed discovering sources from %s (%s)",
                            type(mod).__name__,
                            exc,
                        )
            for src in list_search_sources(stub_app):
                discovered[src.id] = src
        except Exception as exc:
            logger.warning("search: worker module discovery skipped (%s)", exc)

    _process_sources.update(discovered)
    return dict(_process_sources)
