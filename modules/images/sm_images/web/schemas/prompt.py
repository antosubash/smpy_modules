"""Prompt request bodies (bounded) and responses.

``inputs`` says what a group-scope prompt consolidates - the members'
``images``, their image-scope ``results``, or ``both`` - and means nothing for
an image-scope prompt, so it is refused there and defaults to ``images`` for
a group. The check runs on the *merged* prompt for an update
(:func:`check_inputs`). ``scope`` is fixed at creation: an image prompt's
results are per image, a group prompt's per group.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from sm_images.models.enums import PromptScope, ReviewStatus, StepStatus
from sm_images.pipeline.ai.run import IDS_MAX

Inputs = Literal["images", "results", "both"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Instruction = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20000)
]
DEFAULT_GROUP_INPUTS: Inputs = "images"


def check_inputs(scope: PromptScope, inputs: str | None) -> str | None:
    """``inputs`` for ``scope``; ``ValueError`` when it does not apply."""
    if scope is PromptScope.IMAGE:
        if inputs is not None:
            raise ValueError("inputs applies to group-scope prompts only")
        return None
    return inputs or DEFAULT_GROUP_INPUTS


class PromptCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    scope: PromptScope = PromptScope.IMAGE
    instruction: Instruction
    output_schema: dict[str, Any] | None = None
    """A JSON Schema (checked by ``schema_safety``); ``null`` = free text."""
    inputs: Inputs | None = None
    member_prompt_id: uuid.UUID | None = None
    """Group scope with ``inputs`` ``results``/``both`` (required then): the
    collection's image-scope prompt whose per-member results are consolidated."""
    auto_run: bool = False
    """Owner or ``images.manage`` only: it spends AI requests on every new image."""


class PromptUpdate(BaseModel):
    """Only the fields sent change. A new ``instruction`` or ``output_schema``
    bumps the revision, which makes every result made before it stale."""

    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    instruction: Instruction | None = None
    output_schema: dict[str, Any] | None = None
    inputs: Inputs | None = None
    member_prompt_id: uuid.UUID | None = None
    auto_run: bool | None = None


class PromptOut(BaseModel):
    id: uuid.UUID
    collection_id: uuid.UUID
    name: str
    scope: PromptScope
    instruction: str
    output_schema: dict[str, Any] | None
    inputs: str | None
    member_prompt_id: uuid.UUID | None = None
    auto_run: bool
    preset_id: str | None
    preset_prompt_id: str | None = None
    revision: int
    created_at: datetime | None = None
    updated_at: datetime | None = None


class PromptListOut(BaseModel):
    items: list[PromptOut]


class PromptRunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["missing", "stale", "all"] = "missing"
    image_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=IDS_MAX)
    """An image prompt: only these images of its collection; all of them when absent."""
    group_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=IDS_MAX)
    """A group prompt: only these groups of its collection; all of them when absent."""


class PromptRunOut(BaseModel):
    status: Literal["accepted"] = "accepted"
    scope: str
    requested: int | None
    """Images (or groups) given a new run; ``null`` when the walk was queued."""


class PromptResultOut(BaseModel):
    id: int
    prompt_id: uuid.UUID | None
    step: str | None = None
    image_id: uuid.UUID | None
    group_id: uuid.UUID | None
    status: StepStatus
    result_text: str | None
    result_data: dict[str, Any] | None
    model_name: str | None
    error: str | None
    cross_check: dict[str, Any] | None = None
    """A group result's preset cross-check (``{"error": ...}`` when it failed)."""
    prompt_revision: int | None
    stale: bool
    """Produced under an older revision of the prompt."""
    review_status: ReviewStatus
    reviewed_data: dict[str, Any] | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    history: list[dict[str, Any]]
    updated_at: datetime | None = None


class PromptResultPageOut(BaseModel):
    items: list[PromptResultOut]
    next_cursor: int | None
