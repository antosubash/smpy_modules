"""DB-backed settings and module-scoped state container for ``sm_chat``."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from pydantic import Field, ValidationInfo, field_validator
from simple_module_core.settings.settings_base import DbBackedSettings

from sm_chat.core import constants

logger = logging.getLogger(__name__)

_GUARDRAIL_BOUNDS: dict[str, tuple[int, int]] = {
    "max_requests": (constants.MIN_MAX_REQUESTS, constants.DEFAULT_MAX_REQUESTS),
    "max_tokens": (constants.MIN_MAX_TOKENS, constants.DEFAULT_MAX_TOKENS),
}


class ChatSettings(DbBackedSettings):
    """Workspace chat assistant settings (stored in the shared settings DB)."""

    drawer_enabled: bool = Field(
        default=True,
        description="Show the floating assistant drawer on authenticated console pages.",
    )
    system_prompt_extra: str = Field(
        default="",
        description="Optional workspace-specific guidance appended to the assistant prompt.",
    )
    max_requests: int = Field(
        default=constants.DEFAULT_MAX_REQUESTS,
        description="Maximum LLM round-trips per assistant turn (clamped to AI global limits).",
        json_schema_extra={"requires_restart": True},
    )
    max_tokens: int = Field(
        default=constants.DEFAULT_MAX_TOKENS,
        description="Maximum total tokens per assistant turn (clamped to AI global limits).",
        json_schema_extra={"requires_restart": True},
    )

    @field_validator(*_GUARDRAIL_BOUNDS)
    @classmethod
    def _stored_guardrail_tolerated(cls, value: int, info: ValidationInfo) -> int:
        field_name = info.field_name or ""
        minimum, default = _GUARDRAIL_BOUNDS[field_name]
        if value < minimum:
            logger.warning(
                "Ignoring stored %s=%d: it must be >= %d; using default %d.",
                field_name,
                value,
                minimum,
                default,
            )
            return default
        return value


@dataclass
class ChatServices:
    """Chat module singletons stored on ``app.state.sm_chat``."""

    settings: ChatSettings
    tenancy: Any = None
    tenant_header: str | None = None


_current: ChatServices | None = None


def install(services: ChatServices) -> ChatServices:
    """Record the host's ``ChatServices`` instance and return it."""
    global _current
    _current = services
    return services


def reset() -> None:
    """Drop the installed instance (tests only)."""
    global _current
    _current = None


def get_app_services(app: Any) -> ChatServices:
    """Return ``app.state.sm_chat``, creating a default container if absent."""
    existing = getattr(app.state, constants.PACKAGE, None)
    if isinstance(existing, ChatServices):
        return existing
    created = ChatServices(settings=current_settings())
    setattr(app.state, constants.PACKAGE, created)
    return created


def current_settings(app: Any | None = None) -> ChatSettings:
    """Return the hydrated ``ChatSettings`` for ``app`` or the installed host."""
    if app is not None:
        services = getattr(app.state, constants.PACKAGE, None)
        if isinstance(services, ChatServices):
            return services.settings
    if _current is not None:
        return _current.settings
    return ChatSettings()
