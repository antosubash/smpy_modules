"""DB-backed settings and module-scoped state container for ``sm_search``."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from pydantic import Field, field_validator
from simple_module_core.settings.settings_base import DbBackedSettings

from sm_search.core import constants

logger = logging.getLogger(__name__)

_RESTART = {"requires_restart": True}


class SearchSettings(DbBackedSettings):
    """Unified search module settings (stored in the shared settings DB)."""

    public_enabled: bool = Field(
        default=True,
        description="Expose the public site search page and API endpoints.",
    )
    public_route_prefix: str = Field(
        default=constants.PUBLIC_VIEW_PREFIX,
        description="URL prefix where public site search pages are mounted.",
        json_schema_extra=_RESTART,
    )
    semantic_enabled: bool = Field(
        default=False,
        description="Enable optional hybrid semantic ranking using simple_module_ai embeddings.",
    )
    indexing_paused: bool = Field(
        default=False,
        description="Pause background outbox draining (useful during bulk imports).",
    )
    public_rate_limit_per_minute: int = Field(
        default=constants.DEFAULT_PUBLIC_RATE_LIMIT_PER_MINUTE,
        description="Maximum public search requests per minute per client IP.",
    )

    @field_validator("public_route_prefix")
    @classmethod
    def _clean_prefix(cls, value: str) -> str:
        cleaned = "/" + value.strip().strip("/")
        return constants.PUBLIC_VIEW_PREFIX if cleaned == "/" else cleaned

    @field_validator("public_rate_limit_per_minute")
    @classmethod
    def _clamp_rate_limit(cls, value: int) -> int:
        if value < constants.MIN_PUBLIC_RATE_LIMIT_PER_MINUTE:
            logger.warning(
                "Ignoring stored public_rate_limit_per_minute=%d; clamping to %d.",
                value,
                constants.MIN_PUBLIC_RATE_LIMIT_PER_MINUTE,
            )
            return constants.MIN_PUBLIC_RATE_LIMIT_PER_MINUTE
        return min(value, constants.MAX_PUBLIC_RATE_LIMIT_PER_MINUTE)


@dataclass
class SearchServices:
    """Search module singletons stored on ``app.state.sm_search``."""

    settings: SearchSettings
    tenancy: Any = None
    tenant_header: str | None = None
    public_wired: bool = False


_current: SearchServices | None = None


def install(services: SearchServices) -> SearchServices:
    """Record the host's ``SearchServices`` instance and return it."""
    global _current
    _current = services
    return services


def reset() -> None:
    """Drop the installed instance (tests only)."""
    global _current
    _current = None


def get_app_services(app: Any) -> SearchServices:
    """Return ``app.state.sm_search``, creating a default container if absent."""
    existing = getattr(app.state, constants.PACKAGE, None)
    if isinstance(existing, SearchServices):
        return existing
    created = SearchServices(settings=current_settings())
    setattr(app.state, constants.PACKAGE, created)
    return created


def current_settings(app: Any | None = None) -> SearchSettings:
    """Return the hydrated ``SearchSettings`` for ``app`` or the installed host."""
    if app is not None:
        services = getattr(app.state, constants.PACKAGE, None)
        if isinstance(services, SearchServices):
            return services.settings
    if _current is not None:
        return _current.settings
    return SearchSettings()
