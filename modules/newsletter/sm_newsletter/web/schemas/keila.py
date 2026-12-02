"""Request and response schemas for the Keila integration API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sm_newsletter.core.constants import MAX_KEILA_BASE_URL, MAX_KEILA_ID_LEN
from sm_newsletter.core.headers import check_header_text
from sm_newsletter.keila.urls import normalise_base_url


class KeilaSettingsOut(BaseModel):
    enabled: bool
    base_url: str
    effective_base_url: str
    has_api_key: bool
    sender_id: str


class KeilaSettingsSaved(KeilaSettingsOut):
    api_key_cleared: bool


class KeilaSettingsUpdate(BaseModel):
    """Partial update for per-tenant Keila settings. Validated via ``parse_payload``."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    base_url: str | None = Field(default=None, max_length=MAX_KEILA_BASE_URL)
    sender_id: str | None = Field(default=None, max_length=MAX_KEILA_ID_LEN)

    @field_validator("base_url")
    @classmethod
    def _normalise_url(cls, value: str | None) -> str | None:
        return None if value is None else normalise_base_url(value)

    @field_validator("sender_id")
    @classmethod
    def _check_sender_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        check_header_text(value, field="sender_id")
        return value.strip()


class KeilaApiKeyUpdate(BaseModel):
    """Unconstrained on purpose: validation errors must never echo the API key."""

    api_key: str


class KeilaApiKeyOut(BaseModel):
    has_api_key: bool


class KeilaSenderOut(BaseModel):
    id: str
    name: str
    from_email: str
    from_name: str
    reply_to_email: str | None = None
    reply_to_name: str | None = None


class KeilaSendersOut(BaseModel):
    items: list[KeilaSenderOut]


class KeilaTestOut(BaseModel):
    ok: bool
    senders: list[KeilaSenderOut]
    error_code: str | None = None


class KeilaSegmentOut(BaseModel):
    id: str
    name: str
    filter: dict[str, Any] | None = None


class KeilaSegmentsOut(BaseModel):
    items: list[KeilaSegmentOut]
