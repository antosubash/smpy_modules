"""The ``caption`` step: a short alt-text sentence from a vision model (``[ai]``).

A structured call through ``sm_ai.contracts.resolve_model(tier="vision")``
(:func:`sm_images.pipeline.ai.runner.ai_call`): the display copy at ``max_side``,
the step's ``instruction`` and the collection's configured ``language``.

Its output is stored in both the step run's ``output`` and an
``images_prompt_result`` row (``step="caption"``), so editors review, accept,
correct or reject captions in the same review queue as custom prompts. Only an
accepted or corrected caption is exposed as alt text in the public gallery and
the pagebuilder ``ImageGallery`` block.

Registered only when the ``ai`` module and Pydantic AI are installed; without
them a collection that enables ``caption`` keeps it and the runs settle as
``not_installed``.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from sm_images.pipeline import registry
from sm_images.pipeline.step import StepContext, StepOutcome, failure

__all__ = [
    "CAPTION_MAX",
    "CAPTION_OUTPUT_SCHEMA",
    "CAPTION_STEP_ID",
    "DEFAULT_INSTRUCTION",
    "DEFAULT_LANGUAGE",
    "CaptionOutput",
    "CaptionParams",
    "CaptionStep",
    "register_caption",
]

CAPTION_STEP_ID = "caption"
CAPTION_MAX = 500
LANGUAGE_MAX = 32
DEFAULT_LANGUAGE = "en"
DEFAULT_INSTRUCTION = (
    "Write one short sentence describing what this photo shows, suitable as image "
    "alt text. Only describe what is visible. Do not start with 'Image of' or 'Photo of'."
)
CAPTION_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "caption": {"type": "string", "minLength": 1, "maxLength": CAPTION_MAX},
    },
    "required": ["caption"],
}


class CaptionParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: str = Field(DEFAULT_LANGUAGE, min_length=2, max_length=LANGUAGE_MAX)
    instruction: str = Field(DEFAULT_INSTRUCTION, min_length=1, max_length=4000)
    max_side: int = Field(1024, ge=256, le=2048)

    @field_validator("language")
    @classmethod
    def _language(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2 or len(cleaned) > LANGUAGE_MAX or any(c.isspace() for c in cleaned):
            raise ValueError(
                f"language must be a non-empty code or single word of 2 to {LANGUAGE_MAX} chars"
            )
        return cleaned


class CaptionOutput(BaseModel):
    caption: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=CAPTION_MAX)
    ]


def _instruction(params: CaptionParams) -> str:
    return f"{params.instruction}\nWrite the caption in language: {params.language}."


class CaptionStep:
    id = CAPTION_STEP_ID
    version = 1
    requires: tuple[str, ...] = ()
    """The planner adds the enabled display mutator: the picture sent is redacted."""
    mutates_display = False
    sends_display_out = True
    queue = "images_heavy"

    def params_schema(self) -> type[BaseModel]:
        return CaptionParams

    def applies(self, image: Any, params: BaseModel) -> bool:
        return True

    async def run(self, ctx: StepContext) -> StepOutcome:
        from sm_images.pipeline.ai.results import PromptWrite, write_size
        from sm_images.pipeline.ai.runner import ai_call

        params = ctx.params
        assert isinstance(params, CaptionParams)
        result = await ai_call(
            ctx,
            _instruction(params),
            CaptionOutput,
            version=self.version,
            max_side=params.max_side,
            source="images:caption",
            tier="vision",
        )
        if isinstance(result, StepOutcome):
            return result
        data, model_name = result
        caption = data["caption"]
        write = PromptWrite(
            prompt_id=None,
            step=self.id,
            revision=self.version,
            data={"caption": caption},
            text=None,
            model_name=model_name,
        )
        limit = ctx._staging.settings.step_output_max_bytes
        size = write_size(write)
        if size > limit:
            return failure("output_too_large", f"the result is {size} bytes; the limit is {limit}")
        ctx._staging.prompt = write
        return StepOutcome.completed(
            {"caption": caption, "model": model_name, "language": params.language}
        )


def register_caption() -> None:
    from sm_images.pipeline import ai

    if ai.ai_available():
        registry.register_builtin(CaptionStep())
