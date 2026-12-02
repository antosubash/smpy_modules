"""Single-call contract: actual Agents with an in-process provider, never network."""

import asyncio

import httpx
import httpx2
import pytest
from pydantic import BaseModel, Field
from pydantic_ai import BinaryContent
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from sm_ai import contracts


class Answer(BaseModel):
    count: int = Field(alias="n")


@pytest.fixture
def provider(monkeypatch):
    state = {"calls": [], "charges": [], "resolved": [], "answer": "hello", "admit": True}

    def reply(messages, info):
        state["calls"].append((messages, info))
        answer = state["answer"]
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, str):
            return ModelResponse(parts=[TextPart(answer)])
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, answer)])

    def resolve(**kwargs):
        state["resolved"].append(kwargs)
        return FunctionModel(reply, model_name="local-test")

    async def consume(tenant_id, qty=1, **kwargs):
        state["charges"].append((tenant_id, qty, kwargs))
        return state["admit"]

    monkeypatch.setattr(contracts, "resolve_model", resolve)
    monkeypatch.setattr(contracts, "consume_requests", consume)
    return state


def worker(**kwargs):
    return {"tenant_id": "t", "idempotency_key": "job:1", "source": "test:call", **kwargs}


async def test_text_call_resolves_and_charges_once(provider):
    factory = object()
    result = await contracts.call("say hello", str, **worker(session_factory=factory))
    assert (result.output, result.model_name) == ("hello", "local-test")
    assert provider["resolved"] == [{"max_retries": 0}]
    assert provider["charges"] == [
        (
            "t",
            1,
            {
                "idempotency_key": "job:1",
                "source": "test:call",
                "session_factory": factory,
            },
        )
    ]
    assert len(provider["calls"]) == 1


async def test_structured_images_and_consumer_temperature(provider):
    provider["answer"] = {"n": 3}
    image = BinaryContent(data=b"png", media_type="image/png")
    result = await contracts.call("count", Answer, images=[image], temperature=0.0, **worker())
    assert isinstance(result.output, Answer)
    assert result.output.count == 3
    messages, info = provider["calls"][0]
    assert messages[0].parts[0].content == ["count", image]
    assert info.model_settings["temperature"] == 0.0


async def test_missing_configuration_never_charges(provider, monkeypatch):
    def missing(**kwargs):
        raise contracts.AiNotConfiguredError("chat_model")

    monkeypatch.setattr(contracts, "resolve_model", missing)
    with pytest.raises(contracts.AiCallError) as caught:
        await contracts.call("hello", str, **worker())
    assert caught.value.code == "ai_not_configured"
    assert provider["charges"] == provider["calls"] == []


async def test_quota_refusal_never_calls_provider(provider):
    provider["admit"] = False
    with pytest.raises(contracts.AiCallError) as caught:
        await contracts.call("hello", str, **worker())
    assert caught.value.code == "quota_exceeded"
    assert provider["calls"] == []


@pytest.mark.parametrize(
    "answer,code",
    [
        ({"n": "wrong"}, "invalid_output"),
        (ModelHTTPError(status_code=503, model_name="test", body="secret"), "ai_error"),
        (TimeoutError("secret"), "ai_error"),
        (httpx.ReadError("secret"), "ai_error"),
        (httpx2.ReadError("secret"), "ai_error"),
    ],
)
async def test_provider_failures_have_stable_codes_without_retries(provider, answer, code):
    provider["answer"] = answer
    with pytest.raises(contracts.AiCallError) as caught:
        await contracts.call("count", Answer, **worker())
    assert caught.value.code == code
    assert "secret" not in str(caught.value)
    assert len(provider["calls"]) == len(provider["charges"]) == 1


async def test_cancellation_propagates(provider):
    provider["answer"] = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await contracts.call("hello", str, **worker())
    assert len(provider["calls"]) == 1


@pytest.mark.parametrize("charge", [None, object()])
async def test_request_charge_is_not_billed_again(provider, charge):
    result = await contracts.call("hello", str, request_charge=charge)
    assert result.output == "hello"
    assert provider["charges"] == []


async def test_worker_billing_errors_fail_closed(provider, monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("billing broken")

    monkeypatch.setattr(contracts, "consume_requests", broken)
    with pytest.raises(RuntimeError, match="billing broken"):
        await contracts.call("hello", str, **worker())
    assert provider["calls"] == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        worker(idempotency_key=""),
        worker(source=""),
        worker(tenant_id=""),
        worker(request_charge=None),
    ],
)
async def test_a_call_requires_exactly_one_metering_mode(provider, kwargs):
    with pytest.raises(ValueError):
        await contracts.call("hello", str, **kwargs)
    assert provider["charges"] == provider["calls"] == []


async def test_worker_time_limit_is_never_mapped_to_a_provider_failure(provider):
    from celery.exceptions import SoftTimeLimitExceeded

    provider["answer"] = SoftTimeLimitExceeded()
    with pytest.raises(SoftTimeLimitExceeded):
        await contracts.call("hello", str, **worker())


async def test_unexpected_consumer_error_propagates(provider):
    provider["answer"] = RuntimeError("consumer bug")
    with pytest.raises(RuntimeError, match="consumer bug"):
        await contracts.call("hello", str, **worker())


@pytest.mark.parametrize("tier", ["fast", "vision"])
async def test_tier_argument_resolves_requested_tier(provider, monkeypatch, tier):
    from sm_ai.connections import resolve
    from sm_ai.core import services
    from sm_ai.core.settings import AiSettings

    seen = []

    def fake_build(settings, model_name=None, *, tier="chat", max_retries=None, fallback=True):
        seen.append((tier, max_retries))
        return FunctionModel(
            lambda messages, info: ModelResponse(parts=[TextPart("ok")]),
            model_name=f"tier-{tier}",
        )

    services.install(services.AiServices(AiSettings()))
    try:
        monkeypatch.setattr(resolve, "build_chat_model", fake_build)
        result = await contracts.call("hi", str, tier=tier, **worker())
        assert (result.output, result.model_name) == ("ok", f"tier-{tier}")
        assert seen == [(tier, 0)]
    finally:
        services.reset()
