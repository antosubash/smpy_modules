"""Pydantic request and response schemas for ``/api/ai/threads`` endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator

from sm_ai.threads.protocol import ThreadRecord


class ThreadCreateIn(BaseModel):
    agent_id: str = Field(min_length=1, max_length=128)
    scope_type: str | None = Field(default=None, max_length=64)
    scope_id: str | None = Field(default=None, max_length=128)
    title: str = Field(default="", max_length=255)


class ThreadUpdateIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)

    @field_validator("title", mode="before")
    @classmethod
    def _strip_title(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class ThreadUsageOut(BaseModel):
    input_tokens: int
    output_tokens: int
    requests: int


class ThreadSummaryOut(BaseModel):
    id: str
    agent_id: str
    scope_type: str | None
    scope_id: str | None
    title: str
    status: str
    usage: ThreadUsageOut
    created_at: str
    updated_at: str


class ThreadListOut(BaseModel):
    threads: list[ThreadSummaryOut]


class ThreadDetailOut(ThreadSummaryOut):
    messages: list[dict[str, Any]]
    pending_approvals: list[dict[str, Any]]


class ThreadCancelOut(BaseModel):
    cancelled: bool
    local_signalled: bool


def to_thread_summary(rec: ThreadRecord) -> ThreadSummaryOut:
    """Convert a ``ThreadRecord`` into its API summary schema."""
    return ThreadSummaryOut(
        id=rec.id,
        agent_id=rec.agent_id,
        scope_type=rec.scope_type,
        scope_id=rec.scope_id,
        title=rec.title,
        status=rec.status,
        usage=ThreadUsageOut(
            input_tokens=rec.total_input_tokens,
            output_tokens=rec.total_output_tokens,
            requests=rec.total_requests,
        ),
        created_at=rec.created_at.isoformat(),
        updated_at=rec.updated_at.isoformat(),
    )
