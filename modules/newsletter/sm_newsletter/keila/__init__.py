"""Keila integration: URL validation, API v1 client, and per-tenant config."""

from __future__ import annotations

from sm_newsletter.keila.client import KeilaClient
from sm_newsletter.keila.config import (
    KEILA_API_KEY_ENDPOINT,
    MAX_API_KEY_LEN,
    ResolvedKeilaConfig,
    clear_default_url_api_keys,
    get_keila_config,
    refuse_plaintext_keila_key,
    resolve_keila_config,
    set_keila_api_key,
    update_keila_config,
)
from sm_newsletter.keila.types import (
    KeilaClientError,
    KeilaContact,
    KeilaHttpUnavailable,
    KeilaMessageResult,
    KeilaPage,
    KeilaSegment,
    KeilaSender,
    PlaintextKeilaKey,
)
from sm_newsletter.keila.urls import normalise_base_url

__all__ = [
    "KEILA_API_KEY_ENDPOINT",
    "MAX_API_KEY_LEN",
    "KeilaClient",
    "KeilaClientError",
    "KeilaContact",
    "KeilaHttpUnavailable",
    "KeilaMessageResult",
    "KeilaPage",
    "KeilaSegment",
    "KeilaSender",
    "PlaintextKeilaKey",
    "ResolvedKeilaConfig",
    "clear_default_url_api_keys",
    "get_keila_config",
    "normalise_base_url",
    "refuse_plaintext_keila_key",
    "resolve_keila_config",
    "set_keila_api_key",
    "update_keila_config",
]
