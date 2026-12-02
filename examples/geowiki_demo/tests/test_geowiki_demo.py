"""Tests exercising every simple_module_ai extension point in GeoWiki Demo."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from geowiki_demo import constants
from geowiki_demo.agents.assistant import build_agent_definition, register_geowiki_agents
from geowiki_demo.agents.deps import (
    authorize_campaign_scope,
    make_attachment_resolver,
    make_deps_factory,
)
from geowiki_demo.domain.store import get_store
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from sm_ai.contracts import (
    AiRequestContext,
    ApprovalDecision,
    AttachmentInput,
    CustomEventEmitter,
    get_agent,
    run_agent,
    stream_agent,
)


def _ctx(
    *,
    permissions: set[str] | None = None,
    roles: set[str] | None = None,
    scope_type: str | None = constants.SCOPE_TYPE_CAMPAIGN,
    scope_id: str | None = constants.DEFAULT_CAMPAIGN_ID,
    request_metadata: dict | None = None,
    custom_events: CustomEventEmitter | None = None,
) -> AiRequestContext:
    return AiRequestContext(
        tenant_id="default",
        user_id="user-1",
        roles=frozenset(roles or {"labeler"}),
        permissions=frozenset(permissions if permissions is not None else {constants.PERM_LABEL}),
        scope_type=scope_type,
        scope_id=scope_id,
        request_metadata=request_metadata or {},
        custom_events=custom_events,
    )


def test_register_geowiki_agents_on_app() -> None:
    app = FastAPI()
    defn = register_geowiki_agents(app)
    assert get_agent(app, constants.AGENT_ASSISTANT_ID) is defn
    assert defn.tier == "chat"
    assert defn.max_requests == 10
    assert defn.max_tokens == 16_000


async def test_authorize_campaign_scope() -> None:
    ctx = _ctx()
    assert await authorize_campaign_scope(ctx, None, None) is True
    assert await authorize_campaign_scope(ctx, "campaign", constants.DEFAULT_CAMPAIGN_ID) is True
    assert await authorize_campaign_scope(ctx, "campaign", "unknown-campaign") is False
    assert await authorize_campaign_scope(ctx, "project", constants.DEFAULT_CAMPAIGN_ID) is False


async def test_attachment_resolver_resolves_sentinel2_png() -> None:
    app = FastAPI()
    resolver = make_attachment_resolver(app)
    content = await resolver(_ctx(), "parcel:P-42/sentinel2")
    assert content.media_type == "image/png"
    assert bytes(content.data).startswith(b"\x89PNG\r\n\x1a\n")

    with pytest.raises(ValueError, match="Unsupported attachment ref"):
        await resolver(_ctx(), "file:/etc/passwd")

    with pytest.raises(ValueError, match="Unknown parcel"):
        await resolver(_ctx(), "parcel:P-999/sentinel2")


async def test_deps_factory_binds_request_metadata() -> None:
    app = FastAPI()
    factory = make_deps_factory(app)
    deps = await factory(_ctx(request_metadata={"active_parcel_id": "P-42", "viewport": {"z": 14}}))
    assert deps.active_parcel_id == "P-42"
    assert deps.viewport == {"z": 14}
    assert deps.campaign_id == constants.DEFAULT_CAMPAIGN_ID


async def test_permissioned_toolset_hides_reviewer_tools_from_labeler() -> None:
    app = FastAPI()
    defn = build_agent_definition(app)
    seen_tools: list[str] = []

    def capture_tools(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen_tools.extend(t.name for t in info.function_tools)
        return ModelResponse(parts=[TextPart("ok")])

    await run_agent(
        defn,
        "List my tools",
        context=_ctx(permissions={constants.PERM_LABEL}),
        model=FunctionModel(capture_tools),
    )
    assert "get_parcel_info" in seen_tools
    assert "submit_annotation" in seen_tools
    assert "accept_annotation" not in seen_tools
    assert "reject_annotation" not in seen_tools

    reviewer_tools: list[str] = []

    def capture_reviewer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        reviewer_tools.extend(t.name for t in info.function_tools)
        return ModelResponse(parts=[TextPart("ok")])

    await run_agent(
        defn,
        "List reviewer tools",
        context=_ctx(permissions={constants.PERM_LABEL, constants.PERM_REVIEW}),
        model=FunctionModel(capture_reviewer),
    )
    assert "accept_annotation" in reviewer_tools
    assert "reject_annotation" in reviewer_tools


async def test_stream_custom_map_events_and_hitl_workflow() -> None:
    """Exercise map.highlight, map.proposal, HITL approval, and open->submitted->accepted."""
    app = FastAPI()
    defn = build_agent_definition(app)
    store = get_store(app)

    # Turn 1: inspect P-42 (emits map.highlight) and propose delineation (emits map.proposal).
    call_idx = 0

    async def inspect_and_propose(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal call_idx
        call_idx += 1
        if call_idx == 1:
            yield {
                0: DeltaToolCall(
                    name="get_parcel_info",
                    json_args='{"parcel_id": "P-42"}',
                    tool_call_id="tc-1",
                ),
                1: DeltaToolCall(
                    name="propose_delineation",
                    json_args='{"parcel_id": "P-42", "rationale": "Snap to north road edge"}',
                    tool_call_id="tc-2",
                ),
            }
        else:
            yield "Highlighted P-42 and proposed refined polygon."

    chunks = [
        chunk
        async for chunk in stream_agent(
            defn,
            "Inspect P-42 and propose a refined boundary",
            context=_ctx(permissions={constants.PERM_LABEL, constants.PERM_REVIEW}),
            attachments=[AttachmentInput(kind="ref", ref="parcel:P-42/sentinel2")],
            model=FunctionModel(stream_function=inspect_and_propose),
        )
    ]
    custom_names = [c["name"] for c in chunks if c.get("type") == "CUSTOM"]
    assert constants.EVENT_MAP_HIGHLIGHT in custom_names
    assert constants.EVENT_MAP_PROPOSAL in custom_names
    assert store.get("P-42") is not None
    assert store.get("P-42").proposed_polygon is not None  # type: ignore[union-attr]

    # Turn 2: submit_annotation pauses for HITL approval, then executes on approval.
    def submit_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if len(messages) == 1:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "submit_annotation",
                        {"parcel_id": "P-42", "land_cover": "arable_cropland", "notes": "Verified"},
                        tool_call_id="tc-submit",
                    )
                ]
            )
        return ModelResponse(parts=[TextPart("Submitted P-42 for review.")])

    paused = await run_agent(
        defn,
        "Submit P-42 as arable_cropland",
        context=_ctx(permissions={constants.PERM_LABEL, constants.PERM_REVIEW}),
        model=FunctionModel(submit_model),
    )
    assert paused.status == "awaiting_approval"
    assert paused.pending_approvals
    assert paused.pending_approvals[0].tool_name == "submit_annotation"
    assert store.get("P-42").status == "open"  # type: ignore[union-attr]

    def _pending_dict(res) -> dict:
        return {
            "run_id": res.run_id,
            "approvals": [
                {"tool_call_id": tc.tool_call_id, "tool_name": tc.tool_name, "args": tc.args}
                for tc in res.pending_approvals
            ],
        }

    resumed = await run_agent(
        defn,
        None,
        context=_ctx(permissions={constants.PERM_LABEL, constants.PERM_REVIEW}),
        message_history=paused.all_messages,
        pending_approvals=_pending_dict(paused),
        resume=ApprovalDecision(
            run_id=paused.run_id,
            decisions={"tc-submit": True},
        ),
        model=FunctionModel(submit_model),
    )
    assert resumed.status == "completed"
    assert store.get("P-42").status == "submitted"  # type: ignore[union-attr]

    # Turn 3: reviewer accepts P-42 (open -> submitted -> accepted).
    def accept_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if len(messages) == 1:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "accept_annotation",
                        {"parcel_id": "P-42", "reviewer_notes": "Looks great"},
                        tool_call_id="tc-accept",
                    )
                ]
            )
        return ModelResponse(parts=[TextPart("Accepted P-42.")])

    paused_review = await run_agent(
        defn,
        "Accept P-42",
        context=_ctx(permissions={constants.PERM_LABEL, constants.PERM_REVIEW}),
        model=FunctionModel(accept_model),
    )
    assert paused_review.status == "awaiting_approval"
    resumed_review = await run_agent(
        defn,
        None,
        context=_ctx(permissions={constants.PERM_LABEL, constants.PERM_REVIEW}),
        message_history=paused_review.all_messages,
        pending_approvals=_pending_dict(paused_review),
        resume=ApprovalDecision(
            run_id=paused_review.run_id,
            decisions={"tc-accept": True},
        ),
        model=FunctionModel(accept_model),
    )
    assert resumed_review.status == "completed"
    assert store.get("P-42").status == "accepted"  # type: ignore[union-attr]
