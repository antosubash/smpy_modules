"""Pydantic request and response schemas for the webhooks admin API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from sm_webhooks.core import constants


class EndpointCreate(BaseModel):
    name: str = Field(min_length=1, max_length=constants.NAME_LEN)
    url: str = Field(min_length=1, max_length=constants.URL_LEN)
    events: list[str] = Field(min_length=1, max_length=constants.MAX_EVENTS_PER_ENDPOINT)
    enabled: bool = True


class EndpointUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=constants.NAME_LEN)
    url: str | None = Field(default=None, min_length=1, max_length=constants.URL_LEN)
    events: list[str] | None = Field(
        default=None, min_length=1, max_length=constants.MAX_EVENTS_PER_ENDPOINT
    )
    enabled: bool | None = None


class EndpointOut(BaseModel):
    id: str
    name: str
    url: str
    events: list[str]
    enabled: bool
    consecutive_failures: int
    disabled_reason: str | None
    has_previous_secret: bool
    previous_secret_expires_at: datetime | None
    created_at: datetime
    updated_at: datetime


class EndpointCreateOut(EndpointOut):
    signing_secret: str


class RotateSecretOut(BaseModel):
    id: str
    signing_secret: str
    previous_secret_expires_at: datetime | None


class TestEventOut(BaseModel):
    delivery_id: str
    event_id: str
    event_name: str


class DeliveryOut(BaseModel):
    id: str
    endpoint_id: str
    endpoint_name: str | None = None
    event_name: str
    event_id: str
    status: str
    attempts: int
    next_attempt_at: datetime
    http_status: int | None
    error_code: str | None
    response_snippet: str | None
    delivered_at: datetime | None
    created_at: datetime


class DeliveryDetailOut(DeliveryOut):
    payload: dict[str, Any]


class DeliveryListOut(BaseModel):
    items: list[DeliveryOut]
    total: int


class EventTypeOut(BaseModel):
    name: str
    label_key: str
    description_key: str | None = None
