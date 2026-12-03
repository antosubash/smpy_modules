"""Startup-order-independent app-scoped registry of ``ChatProvider`` instances."""

from __future__ import annotations

import re
from typing import Final

from fastapi import FastAPI

from sm_chat.contracts.types import ChatProvider

_STATE_ATTR: Final = "sm_chat_providers"
_PROVIDER_ID_RE: Final = re.compile(r"^[a-z](?:[a-z0-9_-]{0,46}[a-z0-9])?$")


def _providers_map(app: FastAPI) -> dict[str, ChatProvider]:
    providers = getattr(app.state, _STATE_ATTR, None)
    if not isinstance(providers, dict):
        providers = {}
        setattr(app.state, _STATE_ATTR, providers)
    return providers


def register_chat_provider(
    app: FastAPI,
    provider: ChatProvider,
    *,
    replace: bool = False,
) -> None:
    """Register a ``ChatProvider`` on ``app.state`` regardless of module startup order."""
    if "__" in provider.id or not _PROVIDER_ID_RE.fullmatch(provider.id):
        raise ValueError(
            f"Invalid chat provider id {provider.id!r}: must match {_PROVIDER_ID_RE.pattern!r} "
            "and must not contain '__'."
        )
    providers = _providers_map(app)
    if provider.id in providers and not replace:
        raise ValueError(f"Chat provider {provider.id!r} is already registered.")
    providers[provider.id] = provider


def list_chat_providers(app: FastAPI) -> tuple[ChatProvider, ...]:
    """Return all ``ChatProvider`` instances registered on ``app`` in registration order."""
    providers = getattr(app.state, _STATE_ATTR, None)
    if not isinstance(providers, dict):
        return ()
    return tuple(providers.values())


def get_chat_provider(app: FastAPI, provider_id: str) -> ChatProvider | None:
    """Look up a registered ``ChatProvider`` on ``app`` by ``provider_id``."""
    providers = getattr(app.state, _STATE_ATTR, None)
    if not isinstance(providers, dict):
        return None
    return providers.get(provider_id)


def clear_chat_providers(app: FastAPI) -> None:
    """Remove all registered ``ChatProvider`` instances from ``app`` (test helper)."""
    if hasattr(app.state, _STATE_ATTR):
        setattr(app.state, _STATE_ATTR, {})
