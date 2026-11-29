"""Images keeps its privacy/lease policy while AI owns provider execution."""

import pytest
from sm_ai import contracts
from sm_images.pipeline import registry

from tests.support.ai import use_ai_steps
from tests.support.groups import ROLES, group_prompt, group_result, group_with, run_groups


@pytest.fixture
def pipe(file_pipe):
    return file_pipe


@pytest.fixture(autouse=True)
def steps(pipe):
    use_ai_steps()
    yield
    registry.reset_registry()


@pytest.fixture
def shared_calls(monkeypatch):
    calls = []
    real = contracts.call

    async def record(*args, **kwargs):
        calls.append((args, kwargs))
        return await real(*args, **kwargs)

    monkeypatch.setattr(contracts, "call", record)
    return calls


async def test_single_image_uses_shared_contract(pipe, ai, shared_calls):
    coll = await pipe.collection({"classify": {}})
    img = await pipe.image(coll)
    await pipe.run(img)
    assert (await pipe.runs(img))["classify"].status.value == "completed"
    assert len(shared_calls) == 1
    _, kwargs = shared_calls[0]
    assert kwargs["tenant_id"] == "default"
    assert kwargs["source"] == "images:classify"
    assert kwargs["idempotency_key"].startswith("images:step:")
    assert kwargs["session_factory"] is pipe.runtime.session_factory
    assert len(ai.charges) == ai.calls == 1


async def test_privacy_gate_precedes_shared_contract(pipe, ai, shared_calls):
    coll = await pipe.collection({"classify": {}}, protect_originals=True)
    img = await pipe.image(coll)
    await pipe.run(img)
    assert (await pipe.runs(img))["classify"].error_code == "display_not_ready"
    assert shared_calls == ai.charges == []


@pytest.mark.parametrize("code", ["quota_exceeded", "invalid_output", "ai_error"])
async def test_shared_failures_are_step_failures(pipe, ai, monkeypatch, code):
    async def fail(*args, **kwargs):
        raise contracts.AiCallError(code)

    monkeypatch.setattr(contracts, "call", fail)
    coll = await pipe.collection({"classify": {}})
    img = await pipe.image(coll)
    await pipe.run(img)
    run = (await pipe.runs(img))["classify"]
    assert (run.status.value, run.error_code) == ("failed", code)
    assert ai.calls == 0


async def test_group_consolidation_uses_shared_contract(pipe, ai, shared_calls):
    ai.answer = {"verdict": "ok"}
    coll = await pipe.collection({}, group_roles=ROLES)
    group, _ = await group_with(pipe, coll, ROLES[:1])
    prompt = await group_prompt(pipe, coll, inputs="images")
    await run_groups(pipe, prompt, group)
    row = await group_result(pipe, prompt.id, group.id)
    assert row.status.value == "completed", row.error
    assert len(shared_calls) == 1
    _, kwargs = shared_calls[0]
    assert kwargs["temperature"] == 0.0
    assert kwargs["source"] == "images:group_prompt"
    assert kwargs["idempotency_key"].startswith("images:group:")
    assert len(ai.charges) == ai.calls == 1


async def test_provider_soft_timeout_keeps_image_time_limit_semantics(pipe, ai):
    from celery.exceptions import SoftTimeLimitExceeded

    ai.fail = SoftTimeLimitExceeded()
    coll = await pipe.collection({"classify": {}})
    img = await pipe.image(coll)
    with pytest.raises(SoftTimeLimitExceeded):
        await pipe.run(img)
    run = (await pipe.runs(img))["classify"]
    assert (run.status.value, run.error_code) == ("failed", "time_limit")


async def test_provider_soft_timeout_keeps_group_time_limit_semantics(pipe, ai):
    from celery.exceptions import SoftTimeLimitExceeded

    ai.fail = SoftTimeLimitExceeded()
    coll = await pipe.collection({}, group_roles=ROLES)
    group, _ = await group_with(pipe, coll, ROLES[:1])
    prompt = await group_prompt(pipe, coll, inputs="images")
    with pytest.raises(SoftTimeLimitExceeded):
        await run_groups(pipe, prompt, group)
    row = await group_result(pipe, prompt.id, group.id)
    assert (row.status.value, row.error.split(":")[0]) == ("failed", "time_limit")
