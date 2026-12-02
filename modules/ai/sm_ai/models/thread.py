"""SQLModel tables for server-side AI agent threads and messages."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from simple_module_db.models.mixins import MultiTenantMixin
from simple_module_db.models.types import AwareDateTime
from sqlalchemy import JSON, Column, ForeignKey, Index, String, UniqueConstraint
from sqlmodel import Field

from sm_ai.models._base import Base

THREAD_SEQ_CONSTRAINT = "uq_ai_messages_thread_seq"


def utcnow() -> datetime:
    """Timezone-aware UTC timestamp for Python-side column defaults."""
    return datetime.now(UTC)


def _new_id() -> str:
    return str(uuid.uuid4())


class AiThread(Base, MultiTenantMixin, table=True):  # type: ignore[misc]  # pyright: ignore[reportGeneralTypeIssues] - dynamic SQLModel base
    """Server-owned conversation thread for an AI agent run."""

    __tablename__ = "ai_threads"  # pyright: ignore[reportAssignmentType] - SQLModel table name
    __table_args__ = (
        Index("ix_ai_threads_tenant_user_updated", "tenant_id", "user_id", "updated_at"),
        Index("ix_ai_threads_tenant_scope", "tenant_id", "agent_id", "scope_type", "scope_id"),
        Index("ix_ai_threads_status_updated", "status", "updated_at"),
    )

    id: str = Field(default_factory=_new_id, primary_key=True, max_length=64)
    user_id: str = Field(max_length=128, index=True)
    agent_id: str = Field(max_length=128, index=True)
    scope_type: str | None = Field(default=None, max_length=64, index=True)
    scope_id: str | None = Field(default=None, max_length=128, index=True)
    title: str = Field(default="", max_length=255)
    status: str = Field(default="idle", max_length=32, index=True)
    cancel_requested_at: datetime | None = Field(
        default=None,
        sa_type=AwareDateTime(),
        sa_column_kwargs={"nullable": True},
    )
    pending_approval_json: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    total_input_tokens: int = Field(default=0, sa_column_kwargs={"nullable": False})
    total_output_tokens: int = Field(default=0, sa_column_kwargs={"nullable": False})
    total_requests: int = Field(default=0, sa_column_kwargs={"nullable": False})
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=AwareDateTime(),
        sa_column_kwargs={"nullable": False},
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_type=AwareDateTime(),
        sa_column_kwargs={"nullable": False},
    )


class AiMessage(Base, MultiTenantMixin, table=True):  # type: ignore[misc]  # pyright: ignore[reportGeneralTypeIssues] - dynamic SQLModel base
    """One persisted Pydantic AI ``ModelMessage`` belonging to an :class:`AiThread`."""

    __tablename__ = "ai_messages"  # pyright: ignore[reportAssignmentType] - SQLModel table name
    __table_args__ = (
        UniqueConstraint("thread_id", "seq", name=THREAD_SEQ_CONSTRAINT),
        Index("ix_ai_messages_tenant_thread_seq", "tenant_id", "thread_id", "seq"),
    )

    id: str = Field(default_factory=_new_id, primary_key=True, max_length=64)
    thread_id: str = Field(
        sa_column=Column(
            String(64),
            ForeignKey("ai_threads.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    seq: int = Field(sa_column_kwargs={"nullable": False})
    run_id: str = Field(max_length=64, index=True)
    payload_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False),
    )
    input_tokens: int = Field(default=0, sa_column_kwargs={"nullable": False})
    output_tokens: int = Field(default=0, sa_column_kwargs={"nullable": False})
    model_name: str = Field(default="", max_length=128)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=AwareDateTime(),
        sa_column_kwargs={"nullable": False},
    )
