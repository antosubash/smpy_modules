"""Shared factories and DB helpers for AI notification unit tests."""

from __future__ import annotations

from typing import Any

from pydantic_ai import Agent, ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from sm_ai.agents.types import AgentDefinition, AiRequestContext
from sm_ai.core.tenancy import tenant_scope
from sm_notifications.models import Notification
from sqlalchemy import select


def text_model(reply: str = "done") -> FunctionModel:
    def _fn(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(reply)])

    async def _stream_fn(_messages: list[ModelMessage], _info: AgentInfo):
        yield reply

    return FunctionModel(_fn, stream_function=_stream_fn)


def failing_model(exc: Exception | None = None) -> FunctionModel:
    err = exc if exc is not None else RuntimeError("provider exploded")

    def _fn(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        raise err

    async def _stream_fn(_messages: list[ModelMessage], _info: AgentInfo):
        if False:  # pragma: no cover - make async generator
            yield ""
        raise err

    return FunctionModel(_fn, stream_function=_stream_fn)


def make_defn(
    agent_id: str = "demo.agent",
    title: str = "Demo Agent",
    *,
    thread_url: Any = None,
) -> AgentDefinition[None]:
    return AgentDefinition(
        id=agent_id,
        title=title,
        agent=Agent(deps_type=None),
        deps_factory=lambda _ctx: None,
        thread_url=thread_url,
    )


def make_ctx(
    *,
    tenant_id: str = "default",
    user_id: str = "user-1",
    locale: str | None = None,
) -> AiRequestContext:
    meta: dict[str, Any] = {"locale": locale} if locale is not None else {}
    return AiRequestContext(tenant_id=tenant_id, user_id=user_id, request_metadata=meta)


async def all_notifications(factory: Any, tenant_id: str) -> list[Notification]:
    with tenant_scope(tenant_id):
        async with factory() as db:
            rows = await db.execute(select(Notification))
            return list(rows.scalars().all())
