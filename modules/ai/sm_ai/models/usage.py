"""SQLModel table for AI usage events (tokens, latency, outcome — never prompts or replies)."""

from __future__ import annotations

import uuid
from datetime import datetime

from simple_module_db.models.mixins import MultiTenantMixin
from simple_module_db.models.types import AwareDateTime
from sqlalchemy import Index
from sqlmodel import Field

from sm_ai.core.constants import SLOT_CHAT
from sm_ai.models._base import Base
from sm_ai.models.thread import utcnow


def _new_id() -> str:
    return str(uuid.uuid4())


class AiUsageEvent(Base, MultiTenantMixin, table=True):  # type: ignore[misc]  # pyright: ignore[reportGeneralTypeIssues] - dynamic SQLModel base
    """One recorded AI provider call or agent turn for cost and latency visibility.

    Never stores prompt text, reply text, or user-supplied payloads.
    """

    __tablename__ = "ai_usage_events"  # pyright: ignore[reportAssignmentType] - SQLModel table name
    __table_args__ = (
        Index("ix_ai_usage_events_tenant_created", "tenant_id", "created_at"),
        Index("ix_ai_usage_events_tenant_source_created", "tenant_id", "source", "created_at"),
    )

    id: str = Field(default_factory=_new_id, primary_key=True, max_length=64)
    billing_subject: str = Field(default="", max_length=128)
    source: str = Field(default="", max_length=128)
    tier: str = Field(default=SLOT_CHAT, max_length=32)
    model_name: str = Field(default="", max_length=128)
    input_tokens: int = Field(default=0, sa_column_kwargs={"nullable": False})
    output_tokens: int = Field(default=0, sa_column_kwargs={"nullable": False})
    latency_ms: int = Field(default=0, sa_column_kwargs={"nullable": False})
    outcome: str = Field(default="ok", max_length=32)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=AwareDateTime(),
        index=True,
        sa_column_kwargs={"nullable": False},
    )
