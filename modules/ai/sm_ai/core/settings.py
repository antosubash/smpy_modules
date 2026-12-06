"""AI connection settings — DB-backed via ``register_module_settings``.

The module owns *connection* configuration (provider, endpoint, key, model
name); consuming modules own *behaviour* (agents, prompts, temperature,
retries, streaming). Two slots because real deployments run chat and
embeddings as separate endpoints (e.g. two vLLM processes on one GPU host).

No environment, ``.env`` or secrets-file sources (``DbBackedSettings``): an
``SM_AI_*`` variable is dead, so a worker started from another directory can
no longer see a different provider than the web host (#124). Configure on
``/admin/ai/`` (which encrypts the API keys) or headlessly with
``scripts/set_setting.py``. The generic Settings screen links to ``/admin/ai/`` and
refuses writes (``manage_url``, #164), so its validation and key encryption
cannot be bypassed there.

Values persist in the shared settings store at SYSTEM scope and hot-swap on
save: there is one provider configuration — and one API key per slot — for
the whole deployment, shared by every tenant. Nothing is read while booting,
so no field needs a restart.

API keys are stored as ``enc:v2:<fernet>`` — see ``sm_ai.core.crypto``.
"""

from __future__ import annotations

import logging

from pydantic import Field, ValidationInfo, field_validator
from simple_module_core.settings.settings_base import DbBackedSettings

from sm_ai.core import constants

logger = logging.getLogger(__name__)

_GUARDRAIL_BOUNDS: dict[str, tuple[int, int]] = {
    "agent_max_requests": (
        constants.MIN_AGENT_MAX_REQUESTS,
        constants.DEFAULT_AGENT_MAX_REQUESTS,
    ),
    "agent_max_tokens": (
        constants.MIN_AGENT_MAX_TOKENS,
        constants.DEFAULT_AGENT_MAX_TOKENS,
    ),
    "agent_request_timeout_seconds": (
        constants.MIN_AGENT_REQUEST_TIMEOUT_SECONDS,
        constants.DEFAULT_AGENT_REQUEST_TIMEOUT_SECONDS,
    ),
    "thread_retention_days": (
        constants.MIN_THREAD_RETENTION_DAYS,
        constants.DEFAULT_THREAD_RETENTION_DAYS,
    ),
    "usage_retention_days": (
        constants.MIN_USAGE_RETENTION_DAYS,
        constants.DEFAULT_USAGE_RETENTION_DAYS,
    ),
    "max_attachment_bytes": (
        constants.MIN_MAX_ATTACHMENT_BYTES,
        constants.DEFAULT_MAX_ATTACHMENT_BYTES,
    ),
    "max_attachments_per_turn": (
        constants.MIN_MAX_ATTACHMENTS_PER_TURN,
        constants.DEFAULT_MAX_ATTACHMENTS_PER_TURN,
    ),
}


class AiSettings(DbBackedSettings):
    """Connection configuration for the chat, fast, vision and embedding slots,
    plus agent guardrails."""

    # --- chat slot ---
    chat_provider: str = Field(
        default=constants.PROVIDER_ANTHROPIC,
        description="Chat provider: anthropic, openai, google or openai_compatible.",
    )
    chat_model: str = Field(
        default="claude-opus-5", description="Bare model name, no provider prefix."
    )
    chat_base_url: str = Field(
        default="",
        description="Endpoint URL. Required for openai_compatible; optional override otherwise.",
    )
    chat_api_key: str = Field(
        default="", description="Provider API key. Save it on /admin/ai/ to store it encrypted."
    )

    # --- fast slot (optional — falls back to chat when provider & model are blank) ---
    fast_provider: str = Field(
        default="",
        description=(
            "Fast tier provider: anthropic, openai, google or openai_compatible. "
            "Empty: falls back to chat."
        ),
    )
    fast_model: str = Field(
        default="",
        description=(
            "Bare fast model name, no provider prefix. Empty with no provider falls back to chat."
        ),
    )
    fast_base_url: str = Field(
        default="",
        description="Endpoint URL. Required for openai_compatible; optional override otherwise.",
    )
    fast_api_key: str = Field(
        default="", description="Provider API key. Save it on /admin/ai/ to store it encrypted."
    )

    # --- vision slot (optional — falls back to chat when provider & model are blank) ---
    vision_provider: str = Field(
        default="",
        description=(
            "Vision tier provider: anthropic, openai, google or openai_compatible. "
            "Empty: falls back to chat."
        ),
    )
    vision_model: str = Field(
        default="",
        description=(
            "Bare vision model name, no provider prefix. Empty with no provider falls back to chat."
        ),
    )
    vision_base_url: str = Field(
        default="",
        description="Endpoint URL. Required for openai_compatible; optional override otherwise.",
    )
    vision_api_key: str = Field(
        default="", description="Provider API key. Save it on /admin/ai/ to store it encrypted."
    )

    # --- embedding slot (unconfigured by default) ---
    embedding_provider: str = Field(
        default="",
        description=(
            "Embedding provider: openai, google or openai_compatible. Empty: not configured."
        ),
    )
    embedding_model: str = Field(default="", description="Bare embedding model name.")
    embedding_base_url: str = Field(
        default="",
        description="Endpoint URL. Required for openai_compatible; optional override otherwise.",
    )
    embedding_api_key: str = Field(
        default="", description="Provider API key. Save it on /admin/ai/ to store it encrypted."
    )
    # Consumer-visible: vector stores fix their width to it.
    embedding_dim: int = Field(default=0, description="Embedding vector width.")

    # --- agent guardrails ---
    agent_max_requests: int = Field(
        default=constants.DEFAULT_AGENT_MAX_REQUESTS,
        description="Maximum LLM round-trips per agent turn.",
    )
    agent_max_tokens: int = Field(
        default=constants.DEFAULT_AGENT_MAX_TOKENS,
        description="Maximum total tokens per agent turn.",
    )
    agent_request_timeout_seconds: int = Field(
        default=constants.DEFAULT_AGENT_REQUEST_TIMEOUT_SECONDS,
        description="Per-turn agent timeout in seconds.",
    )
    thread_retention_days: int = Field(
        default=constants.DEFAULT_THREAD_RETENTION_DAYS,
        description="Days to retain idle threads (0 keeps indefinitely).",
    )
    usage_retention_days: int = Field(
        default=constants.DEFAULT_USAGE_RETENTION_DAYS,
        description="Days to retain usage events (0 keeps indefinitely).",
    )
    max_attachment_bytes: int = Field(
        default=constants.DEFAULT_MAX_ATTACHMENT_BYTES,
        description="Maximum size in bytes for each inline image attachment.",
    )
    max_attachments_per_turn: int = Field(
        default=constants.DEFAULT_MAX_ATTACHMENTS_PER_TURN,
        description="Maximum number of image attachments per user turn.",
    )

    # --- network (#347) ---
    allow_private_base_url: bool = Field(
        default=False,
        description=(
            "Allow a base URL on a private or local address, for a local endpoint such as "
            "Ollama or an in-network gateway. Off: a base URL must resolve to public "
            "addresses only. Changing it needs settings.edit as well as ai.manage."
        ),
    )

    @field_validator("embedding_dim")
    @classmethod
    def _stored_dim_tolerated(cls, value: int) -> int:
        # Tolerant, not a bound: hydration constructs this class from the
        # store, and the framework replaces a class that will not construct
        # with *all* defaults — the chat slot and its key would go with a bad
        # width. The API rejects a negative value before it is ever stored;
        # one written by set_setting.py reads as unset.
        if value < constants.MIN_EMBEDDING_DIM:
            logger.warning("Ignoring stored embedding_dim=%d: it must be >= 0.", value)
            return 0
        return value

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
