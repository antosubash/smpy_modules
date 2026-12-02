"""Integration tests for automatic usage capture in ``contracts.call`` and agent runtime."""

from __future__ import annotations

import asyncio

import pytest
from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RequestUsage
from sm_ai import contracts
from sm_ai.agents.runtime import run_agent, stream_agent
from sm_ai.agents.types import AgentDefinition, AgentRuntimeError, AiRequestContext
from sm_ai.core import services
from sm_ai.core.settings import AiSettings
from sm_ai.core.tenancy import tenant_scope
from sm_ai.models import AiUsageEvent
from sqlmodel import col, select


async def test_contracts_call_records_success_and_errors(usage_db, monkeypatch):
    services.install(services.AiServices(settings=AiSettings(), session_factory=usage_db))
    state: dict[str, object] = {"reply": "ok", "admit": True}

    def reply(_messages, _info):
        ans = state["reply"]
        if isinstance(ans, BaseException):
            raise ans
        return ModelResponse(
            parts=[TextPart(str(ans))],
            usage=RequestUsage(input_tokens=11, output_tokens=7),
        )

    monkeypatch.setattr(
        contracts, "resolve_model", lambda **_kw: FunctionModel(reply, model_name="fn-chat")
    )

    async def fake_consume(_tenant_id, _qty=1, **_kw):
        return bool(state["admit"])

    monkeypatch.setattr(contracts, "consume_requests", fake_consume)
    try:
        res = await contracts.call(
            "secret prompt never stored",
            str,
            request_charge=None,
            source="news:summarise",
        )
        assert res.output == "ok"

        state["reply"] = ModelHTTPError(status_code=503, model_name="fn-chat", body="boom")
        with pytest.raises(contracts.AiCallError) as caught:
            await contracts.call(
                "hi",
                str,
                tenant_id="acme",
                idempotency_key="job:1",
                source="images:classify",
                session_factory=usage_db,
            )
        assert caught.value.code == "ai_error"

        state["admit"] = False
        with pytest.raises(contracts.AiCallError) as caught_q:
            await contracts.call(
                "hi",
                str,
                tenant_id="acme",
                idempotency_key="job:2",
                source="images:classify",
                session_factory=usage_db,
            )
        assert caught_q.value.code == "quota_exceeded"
    finally:
        services.reset()

    async with usage_db() as session:
        with tenant_scope("default"):
            default_rows = (await session.execute(select(AiUsageEvent))).scalars().all()
        assert len(default_rows) == 1
        assert default_rows[0].source == "news:summarise"
        assert default_rows[0].model_name == "fn-chat"
        assert default_rows[0].input_tokens == 11
        assert default_rows[0].output_tokens == 7
        assert default_rows[0].outcome == "ok"

        with tenant_scope("acme"):
            acme_rows = (
                (
                    await session.execute(
                        select(AiUsageEvent).order_by(col(AiUsageEvent.created_at))
                    )
                )
                .scalars()
                .all()
            )
        assert [(r.source, r.outcome) for r in acme_rows] == [
            ("images:classify", "ai_error"),
            ("images:classify", "quota_exceeded"),
        ]


async def test_agent_runtime_records_run_and_stream_usage(usage_db):
    services.install(services.AiServices(settings=AiSettings(), session_factory=usage_db))

    def reply(_messages, _info):
        return ModelResponse(
            parts=[TextPart("hello")],
            usage=RequestUsage(input_tokens=25, output_tokens=15),
            model_name="agent-model",
        )

    async def stream_reply(_messages, _info):
        yield "hello"

    defn = AgentDefinition(
        id="assistant",
        title="Assistant",
        tier="fast",
        agent=Agent(
            FunctionModel(reply, stream_function=stream_reply, model_name="agent-model")
        ),
        deps_factory=lambda _ctx: None,
    )
    ctx = AiRequestContext(tenant_id="acme", user_id="u1")
    try:
        res = await run_agent(defn, "hi", context=ctx)
        assert res.status == "completed"

        chunks = [c async for c in stream_agent(defn, "stream hi", context=ctx)]
        assert any(c.get("type") == "RUN_FINISHED" for c in chunks)
    finally:
        services.reset()

    async with usage_db() as session:
        with tenant_scope("acme"):
            rows = (
                (
                    await session.execute(
                        select(AiUsageEvent).order_by(col(AiUsageEvent.created_at))
                    )
                )
                .scalars()
                .all()
            )
    assert len(rows) == 2
    assert all(r.source == "agent:assistant" for r in rows)
    assert all(r.tier == "fast" for r in rows)
    assert all(r.model_name == "agent-model" for r in rows)
    assert rows[0].input_tokens == 25 and rows[0].output_tokens == 15
    assert all(r.outcome == "ok" for r in rows)


class _StrictNum(BaseModel):
    n: int


async def test_call_preserves_tokens_on_invalid_output_and_request_billing_subject(
    usage_db, monkeypatch
):
    services.install(services.AiServices(settings=AiSettings(), session_factory=usage_db))

    def bad_reply(_messages, info):
        if info.output_tools:
            return ModelResponse(
                parts=[ToolCallPart(info.output_tools[0].name, {"n": "not-int"})],
                usage=RequestUsage(input_tokens=19, output_tokens=8),
            )
        return ModelResponse(
            parts=[TextPart("ok")],
            usage=RequestUsage(input_tokens=5, output_tokens=2),
        )

    monkeypatch.setattr(
        contracts, "resolve_model", lambda **_kw: FunctionModel(bad_reply, model_name="fn-strict")
    )
    try:
        res = await contracts.call(
            "hi",
            str,
            request_charge=object(),
            source="news:edit",
            billing_subject="user:u-77",
        )
        assert res.output == "ok"

        with pytest.raises(contracts.AiCallError) as caught:
            await contracts.call(
                "count",
                _StrictNum,
                request_charge=None,
                source="news:parse",
                billing_subject="user:u-77",
            )
        assert caught.value.code == "invalid_output"
    finally:
        services.reset()

    async with usage_db() as session:
        with tenant_scope("default"):
            rows = (
                (await session.execute(select(AiUsageEvent).order_by(col(AiUsageEvent.created_at))))
                .scalars()
                .all()
            )
    assert len(rows) == 2
    assert rows[0].billing_subject == "user:u-77" and rows[0].outcome == "ok"
    assert rows[1].outcome == "invalid_output"
    assert rows[1].input_tokens == 19 and rows[1].output_tokens == 8


async def test_preconfigured_agent_model_name_on_error_and_cancel_during_telemetry(
    usage_db, monkeypatch
):
    from sm_ai.agents import runtime as runtime_mod

    services.install(services.AiServices(settings=AiSettings(), session_factory=usage_db))

    def boom(_messages, _info):
        raise ModelHTTPError(status_code=503, model_name="preconf-m", body="err")

    defn_err = AgentDefinition(
        id="preconf",
        title="Preconf",
        agent=Agent(FunctionModel(boom, model_name="preconf-m")),
        deps_factory=lambda _c: None,
    )
    ctx = AiRequestContext(tenant_id="acme", user_id="u1")
    try:
        with pytest.raises(AgentRuntimeError):
            await run_agent(defn_err, "hi", context=ctx)

        entered = asyncio.Event()

        async def blocking_record(*_args, **_kwargs):
            entered.set()
            await asyncio.sleep(5)

        monkeypatch.setattr(runtime_mod, "record_agent_usage", blocking_record)
        defn_ok = AgentDefinition(
            id="cancel-tel",
            title="CancelTel",
            agent=Agent(
                FunctionModel(
                    lambda _m, _i: ModelResponse(parts=[TextPart("ok")]),
                    model_name="tel-m",
                )
            ),
            deps_factory=lambda _c: None,
        )
        task = asyncio.create_task(run_agent(defn_ok, "hi", context=ctx))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        services.reset()

    async with usage_db() as session:
        with tenant_scope("acme"):
            rows = (
                (await session.execute(select(AiUsageEvent).order_by(col(AiUsageEvent.created_at))))
                .scalars()
                .all()
            )
    assert [(r.source, r.model_name, r.outcome) for r in rows] == [
        ("agent:preconf", "preconf-m", "ai_error"),
        ("agent:cancel-tel", "tel-m", "cancelled"),
    ]
