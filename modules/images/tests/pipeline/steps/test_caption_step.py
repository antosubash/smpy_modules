"""The built-in ``caption`` step through the executor (no network, no billing)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from sm_ai import contracts
from sm_ai.contracts import AiNotConfiguredError
from sm_images.models import PromptResult
from sm_images.models.enums import ReviewStatus, StepStatus
from sm_images.pipeline import registry
from sm_images.pipeline.orchestrate import rerun_image
from sm_images.pipeline.steps.caption import CAPTION_STEP_ID, CaptionParams
from sqlalchemy import select, update

from tests.support.ai import use_ai_steps
from tests.support.pipeline import Blur, jpeg


@pytest.fixture(autouse=True)
def _ai_registry(pipe):
    use_ai_steps()
    yield
    registry.reset_registry()


async def _caption_results(pipe) -> list[PromptResult]:
    async with pipe.db_state.session_factory() as s:
        stmt = select(PromptResult).where(PromptResult.step == CAPTION_STEP_ID)
        return list((await s.execute(stmt)).scalars())


def test_caption_params_validate_language() -> None:
    assert CaptionParams().language == "en"
    assert CaptionParams(language=" de ").language == "de"
    for bad in ("", " ", "a", "en us", "de\nfr", "x" * 33):
        with pytest.raises(ValidationError):
            CaptionParams(language=bad)


async def test_caption_uses_vision_tier_language_and_creates_unreviewed_result(
    pipe, ai, monkeypatch
):
    shared_calls: list[dict] = []
    real_call = contracts.call

    async def record(*args, **kwargs):
        shared_calls.append(kwargs)
        return await real_call(*args, **kwargs)

    monkeypatch.setattr(contracts, "call", record)
    ai.answer = {"caption": "Ein rotes Haus neben einem See."}
    coll = await pipe.collection({"caption": {"language": "de"}})
    img = await pipe.image(coll, jpeg((2000, 1000)))
    await pipe.run(img)

    run = (await pipe.runs(img))[CAPTION_STEP_ID]
    assert run.status is StepStatus.COMPLETED, run.error_message
    assert run.output == {
        "caption": "Ein rotes Haus neben einem See.",
        "model": "fake-vision",
        "language": "de",
    }
    assert run.step_version == 1
    assert ai.resolved[0]["tier"] == "vision"
    assert ai.resolved[0]["max_retries"] == 0
    assert shared_calls[0]["tier"] == "vision"
    assert shared_calls[0]["source"] == "images:caption"
    assert "language: de" in ai.prompts[0]
    (picture,) = ai.pictures
    assert max(picture.size) == 1024

    (row,) = await _caption_results(pipe)
    assert row.prompt_id is None
    assert row.step == CAPTION_STEP_ID
    assert row.status is StepStatus.COMPLETED
    assert row.result_data == {"caption": "Ein rotes Haus neben einem See."}
    assert row.review_status is ReviewStatus.UNREVIEWED
    assert row.reviewed_data is None


async def test_caption_sends_redacted_display_copy(pipe, ai):
    use_ai_steps(Blur())
    ai.answer = {"caption": "A blurred green frame."}
    coll = await pipe.collection({"acme.blur": {}, "caption": {}})
    img = await pipe.image(coll, jpeg((64, 48), "red"))
    await pipe.run(img)
    assert (await pipe.status(img))[CAPTION_STEP_ID] == "completed"
    (picture,) = ai.pictures
    r, g, _ = picture.convert("RGB").getpixel((5, 5))
    assert g > r


async def test_caption_respects_privacy_gate_quota_and_unconfigured_ai(pipe, ai, monkeypatch):
    coll_priv = await pipe.collection({"caption": {}}, protect_originals=True)
    img_priv = await pipe.image(coll_priv)
    await pipe.run(img_priv)
    assert (await pipe.runs(img_priv))[CAPTION_STEP_ID].error_code == "display_not_ready"
    assert ai.calls == 0 and ai.charges == []

    ai.admit = False
    coll = await pipe.collection({"caption": {}})
    img_quota = await pipe.image(coll)
    await pipe.run(img_quota)
    assert (await pipe.runs(img_quota))[CAPTION_STEP_ID].error_code == "quota_exceeded"
    assert ai.calls == 0

    ai.admit = True

    def unconfigured(model_name=None, **kw):
        raise AiNotConfiguredError("vision_model", "Set a model.")

    monkeypatch.setattr(contracts, "resolve_model", unconfigured)
    img_cfg = await pipe.image(coll)
    await pipe.run(img_cfg)
    assert (await pipe.runs(img_cfg))[CAPTION_STEP_ID].error_code == "ai_not_configured"


async def test_caption_rerun_resets_review_with_history_and_failure_keeps_accepted(pipe, ai):
    from datetime import UTC, datetime

    from pydantic_ai.exceptions import ModelHTTPError

    ai.answer = {"caption": "First caption."}
    coll = await pipe.collection({"caption": {}})
    img = await pipe.image(coll)
    await pipe.run(img)
    (row,) = await _caption_results(pipe)

    async with pipe.db_state.session_factory() as s:
        await s.execute(
            update(PromptResult)
            .where(PromptResult.id == row.id)
            .values(
                review_status=ReviewStatus.ACCEPTED,
                reviewed_data={"caption": "First caption."},
                reviewed_by="editor",
                reviewed_at=datetime.now(UTC),
            )
        )
        await s.commit()

    # A failed re-run keeps the accepted caption intact.
    ai.fail = ModelHTTPError(status_code=503, model_name="fake-vision", body="down")
    await rerun_image(pipe.runtime, "default", img, "force")
    (after_fail,) = await _caption_results(pipe)
    assert after_fail.status is StepStatus.FAILED
    assert after_fail.review_status is ReviewStatus.ACCEPTED
    assert after_fail.reviewed_data == {"caption": "First caption."}

    # A completed re-run resets review to unreviewed and moves prior verdict into history.
    ai.fail = None
    ai.answer = {"caption": "Second caption."}
    await rerun_image(pipe.runtime, "default", img, "force")
    (after_ok,) = await _caption_results(pipe)
    assert after_ok.status is StepStatus.COMPLETED
    assert after_ok.result_data == {"caption": "Second caption."}
    assert after_ok.review_status is ReviewStatus.UNREVIEWED
    assert after_ok.reviewed_data is None
    assert [h["review_status"] for h in after_ok.history] == ["accepted"]


async def test_caption_absent_without_ai_module(pipe, ai, monkeypatch):
    import sm_images.pipeline.ai as ai_pkg
    from sm_images.pipeline.extensions import load_extensions

    monkeypatch.setattr(ai_pkg, "ai_available", lambda: False)
    registry.reset_registry()
    load_extensions()
    assert registry.get_step(CAPTION_STEP_ID) is None
    coll = await pipe.collection({"caption": {}})
    img = await pipe.image(coll)
    await pipe.run(img)
    run = (await pipe.runs(img))[CAPTION_STEP_ID]
    assert (run.status.value, run.error_code) == ("skipped", "not_installed")
    assert await _caption_results(pipe) == [] and ai.calls == 0
