"""DTOs for the AI settings API. Secrets never travel outward — reads carry
``has_*_api_key`` booleans; writes treat blank as "keep" and ``clear_*`` as
explicit removal."""

from __future__ import annotations

from pydantic import ValidationInfo, field_validator
from sqlmodel import SQLModel

from sm_ai.core import constants

_GUARDRAIL_MINS: dict[str, int] = {
    "agent_max_requests": constants.MIN_AGENT_MAX_REQUESTS,
    "agent_max_tokens": constants.MIN_AGENT_MAX_TOKENS,
    "agent_request_timeout_seconds": constants.MIN_AGENT_REQUEST_TIMEOUT_SECONDS,
    "thread_retention_days": constants.MIN_THREAD_RETENTION_DAYS,
    "usage_retention_days": constants.MIN_USAGE_RETENTION_DAYS,
    "max_attachment_bytes": constants.MIN_MAX_ATTACHMENT_BYTES,
    "max_attachments_per_turn": constants.MIN_MAX_ATTACHMENTS_PER_TURN,
}


class AiSettingsOut(SQLModel):
    """Current AI settings with secrets reduced to presence flags.

    Carries the allowed provider ids so the settings page renders its
    dropdowns from the same tuples the validators enforce — the frontend
    holds no provider list of its own.
    """

    chat_providers: list[str] = list(constants.CHAT_PROVIDERS)
    embedding_providers: list[str] = list(constants.EMBEDDING_PROVIDERS)
    chat_provider: str
    chat_model: str
    chat_base_url: str
    has_chat_api_key: bool
    fast_provider: str = ""
    fast_model: str = ""
    fast_base_url: str = ""
    has_fast_api_key: bool = False
    vision_provider: str = ""
    vision_model: str = ""
    vision_base_url: str = ""
    has_vision_api_key: bool = False
    embedding_provider: str
    embedding_model: str
    embedding_base_url: str
    has_embedding_api_key: bool
    embedding_dim: int
    agent_max_requests: int = constants.DEFAULT_AGENT_MAX_REQUESTS
    agent_max_tokens: int = constants.DEFAULT_AGENT_MAX_TOKENS
    agent_request_timeout_seconds: int = constants.DEFAULT_AGENT_REQUEST_TIMEOUT_SECONDS
    thread_retention_days: int = constants.DEFAULT_THREAD_RETENTION_DAYS
    usage_retention_days: int = constants.DEFAULT_USAGE_RETENTION_DAYS
    max_attachment_bytes: int = constants.DEFAULT_MAX_ATTACHMENT_BYTES
    max_attachments_per_turn: int = constants.DEFAULT_MAX_ATTACHMENTS_PER_TURN
    allow_private_base_url: bool = False

    @field_validator("chat_provider", "fast_provider", "vision_provider", "embedding_provider")
    @classmethod
    def _normalize_provider(cls, value: str) -> str:
        # Env-seeded values may be mixed-case ("Anthropic"): resolve.py and
        # the update validator both accept them via strip().lower(), so the
        # read path must normalize the same way or the settings dropdown
        # renders no selection against the lowercase option ids.
        return value.strip().lower()


class AiSettingsUpdate(SQLModel):
    """Partial update. Key fields: blank/omitted = keep the stored key."""

    chat_provider: str | None = None
    chat_model: str | None = None
    chat_base_url: str | None = None
    chat_api_key: str | None = None
    clear_chat_api_key: bool = False
    fast_provider: str | None = None
    fast_model: str | None = None
    fast_base_url: str | None = None
    fast_api_key: str | None = None
    clear_fast_api_key: bool = False
    vision_provider: str | None = None
    vision_model: str | None = None
    vision_base_url: str | None = None
    vision_api_key: str | None = None
    clear_vision_api_key: bool = False
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_base_url: str | None = None
    embedding_api_key: str | None = None
    clear_embedding_api_key: bool = False
    embedding_dim: int | None = None
    agent_max_requests: int | None = None
    agent_max_tokens: int | None = None
    agent_request_timeout_seconds: int | None = None
    thread_retention_days: int | None = None
    usage_retention_days: int | None = None
    max_attachment_bytes: int | None = None
    max_attachments_per_turn: int | None = None
    allow_private_base_url: bool | None = None
    """Needs ``settings.edit`` as well as ``ai.manage`` to change (#347)."""

    @field_validator("chat_provider")
    @classmethod
    def _chat_provider_known(cls, value: str | None) -> str | None:
        # Normalize the same way resolve.py reads (strip().lower()): an
        # "Anthropic" stored by set_setting.py works at runtime and must not brick every
        # save on the settings page until the provider is re-picked.
        if value is None:
            return value
        value = value.strip().lower()
        if value not in constants.CHAT_PROVIDERS:
            raise ValueError(f"chat_provider must be one of {constants.CHAT_PROVIDERS}")
        return value

    @field_validator("fast_provider", "vision_provider")
    @classmethod
    def _optional_chat_provider_known(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is None:
            return value
        value = value.strip().lower()
        if value != "" and value not in constants.CHAT_PROVIDERS:
            raise ValueError(
                f"{info.field_name} must be empty or one of {constants.CHAT_PROVIDERS}"
            )
        return value

    @field_validator("embedding_provider")
    @classmethod
    def _embedding_provider_known(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip().lower()
        if value != "" and value not in constants.EMBEDDING_PROVIDERS:
            raise ValueError(
                f"embedding_provider must be empty or one of {constants.EMBEDDING_PROVIDERS}"
            )
        return value

    @field_validator("chat_model")
    @classmethod
    def _chat_model_not_blank(cls, value: str | None) -> str | None:
        # The chat slot is required: without this, a whitespace-only value
        # strips to "" in build_changes and silently wipes the model, failing
        # every consumer resolve_model() until an admin re-enters it.
        if value is not None and not value.strip():
            raise ValueError("chat_model must not be blank")
        return value

    @field_validator("embedding_dim")
    @classmethod
    def _dim_non_negative(cls, value: int | None) -> int | None:
        if value is not None and value < constants.MIN_EMBEDDING_DIM:
            raise ValueError(f"embedding_dim must be >= {constants.MIN_EMBEDDING_DIM}")
        return value

    @field_validator(*_GUARDRAIL_MINS)
    @classmethod
    def _guardrail_in_bounds(cls, value: int | None, info: ValidationInfo) -> int | None:
        if value is None:
            return value
        field_name = info.field_name or ""
        minimum = _GUARDRAIL_MINS[field_name]
        if value < minimum:
            raise ValueError(f"{field_name} must be >= {minimum}")
        return value


class AiTestRequest(SQLModel):
    """Which slot to test."""

    slot: str

    @field_validator("slot")
    @classmethod
    def _slot_known(cls, value: str) -> str:
        if value not in constants.TEST_SLOTS:
            raise ValueError(f"slot must be one of {constants.TEST_SLOTS}")
        return value


class AiModelsResult(SQLModel):
    """What a slot's endpoint serves. Failure is a result, never a 500."""

    ok: bool
    models: list[str] = []
    truncated: bool = False
    """More models were served than ``discovery.MAX_MODELS``; the rest are cut."""
    error: str = ""
    """A fixed message for ``code``; never the provider's own text (#347)."""
    code: str = ""
    """Why it failed: one of ``sm_ai.web.probe_errors.CODES``; empty on success."""
    status: int = 0
    """The endpoint's HTTP status for ``unauthorised`` and ``http_error``, else 0."""


class AiTestResult(SQLModel):
    """Outcome of one test call. Failure is a result, never a 500."""

    ok: bool
    model: str = ""
    latency_ms: int = 0
    error: str = ""
    """A fixed message for ``code``; never the provider's own text (#347)."""
    code: str = ""
    """Why it failed: one of ``sm_ai.web.probe_errors.CODES``; empty on success."""
    status: int = 0
    """The endpoint's HTTP status for ``unauthorised`` and ``http_error``, else 0."""
