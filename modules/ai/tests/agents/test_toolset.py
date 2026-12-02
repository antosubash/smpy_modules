"""Tests for PermissionedToolset: schema hiding, execution blocking, and HITL approval."""

from __future__ import annotations

import pytest
from pydantic_ai import (
    Agent,
    ApprovalRequired,
    DeferredToolRequests,
    DeferredToolResults,
    FunctionToolset,
    RunContext,
    ToolApproved,
)
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from sm_ai.agents.toolset import PermissionedToolset, ToolPermissionError, ToolPolicy
from sm_ai.agents.types import AiRequestContext


def _build_inner_toolset() -> FunctionToolset[AiRequestContext]:
    ts: FunctionToolset[AiRequestContext] = FunctionToolset()

    @ts.tool_plain
    def suggest_label(region: str) -> str:
        return f"suggested:{region}"

    @ts.tool_plain
    def approve_submission(submission_id: str) -> str:
        return f"approved:{submission_id}"

    @ts.tool_plain
    def delete_campaign(campaign_id: str) -> str:
        return f"deleted:{campaign_id}"

    return ts


_POLICIES = {
    "suggest_label": ToolPolicy(roles=("labeler", "reviewer")),
    "approve_submission": ToolPolicy(permissions=("geo.review",), roles=("reviewer",)),
    "delete_campaign": ToolPolicy(roles=("reviewer",), requires_approval=True),
}


@pytest.mark.anyio
async def test_unauthorized_tools_are_hidden_from_llm_schemas() -> None:
    seen_tool_names: list[str] = []

    def inspect_model(_messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen_tool_names.extend(t.name for t in info.function_tools)
        return ModelResponse(parts=[TextPart("ok")])

    labeler_ctx = AiRequestContext(
        tenant_id="t1",
        user_id="u1",
        roles=frozenset({"labeler"}),
        permissions=frozenset(),
    )
    toolset = PermissionedToolset(_build_inner_toolset(), _POLICIES, labeler_ctx)
    agent: Agent[AiRequestContext, str] = Agent(FunctionModel(inspect_model), toolsets=[toolset])

    result = await agent.run("help me", deps=labeler_ctx)
    assert result.output == "ok"
    assert seen_tool_names == ["suggest_label"]
    assert "approve_submission" not in seen_tool_names
    assert "delete_campaign" not in seen_tool_names


@pytest.mark.anyio
async def test_direct_call_tool_rechecks_authorization_defense_in_depth() -> None:
    labeler_ctx = AiRequestContext(
        tenant_id="t1",
        user_id="u1",
        roles=frozenset({"labeler"}),
        permissions=frozenset(),
    )
    inner = _build_inner_toolset()
    toolset = PermissionedToolset(inner, _POLICIES, labeler_ctx)
    run_ctx = RunContext(deps=labeler_ctx, model=TestModel(), usage=RunUsage())
    inner_tools = await inner.get_tools(run_ctx)

    with pytest.raises(ToolPermissionError, match="approve_submission"):
        await toolset.call_tool(
            "approve_submission",
            {"submission_id": "42"},
            run_ctx,
            inner_tools["approve_submission"],
        )


@pytest.mark.anyio
async def test_requires_approval_raises_then_executes_when_approved() -> None:
    reviewer_ctx = AiRequestContext(
        tenant_id="t1",
        user_id="u2",
        roles=frozenset({"reviewer"}),
        permissions=frozenset({"geo.review"}),
    )
    inner = _build_inner_toolset()
    toolset = PermissionedToolset(inner, _POLICIES, lambda ctx: ctx.deps)

    # Direct call_tool without approval raises ApprovalRequired.
    run_ctx = RunContext(deps=reviewer_ctx, model=TestModel(), usage=RunUsage())
    tools = await toolset.get_tools(run_ctx)
    assert set(tools.keys()) == {"suggest_label", "approve_submission", "delete_campaign"}
    with pytest.raises(ApprovalRequired):
        await toolset.call_tool(
            "delete_campaign", {"campaign_id": "99"}, run_ctx, tools["delete_campaign"]
        )

    # End-to-end pause & resume with FunctionModel.
    step = 0

    def model_fn(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        nonlocal step
        step += 1
        if step == 1:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="delete_campaign",
                        args={"campaign_id": "99"},
                        tool_call_id="tc-del-1",
                    )
                ]
            )
        return ModelResponse(parts=[TextPart("Campaign deleted.")])

    agent: Agent[AiRequestContext, str | DeferredToolRequests] = Agent(
        FunctionModel(model_fn),
        output_type=[str, DeferredToolRequests],
        toolsets=[toolset],
    )
    paused = await agent.run("delete campaign 99", deps=reviewer_ctx)
    assert isinstance(paused.output, DeferredToolRequests)
    assert paused.output.approvals[0].tool_call_id == "tc-del-1"

    resumed = await agent.run(
        deps=reviewer_ctx,
        message_history=paused.all_messages(),
        deferred_tool_results=DeferredToolResults(approvals={"tc-del-1": ToolApproved()}),
    )
    assert resumed.output == "Campaign deleted."


def test_tool_policy_wildcard_permission_grant_respects_roles() -> None:
    perm_only = ToolPolicy(permissions=("geo.write", "geo.delete"))
    perm_and_role = ToolPolicy(permissions=("geo.write",), roles=("reviewer",))

    admin_wildcard = AiRequestContext(
        tenant_id="t1", user_id="a1", roles=frozenset({"admin"}), permissions=frozenset({"*"})
    )
    assert perm_only.is_allowed(admin_wildcard) is True
    assert perm_and_role.is_allowed(admin_wildcard) is False

    reviewer_wildcard = AiRequestContext(
        tenant_id="t1", user_id="a2", roles=frozenset({"reviewer"}), permissions=frozenset({"*"})
    )
    assert perm_only.is_allowed(reviewer_wildcard) is True
    assert perm_and_role.is_allowed(reviewer_wildcard) is True

    no_perms = AiRequestContext(
        tenant_id="t1", user_id="u1", roles=frozenset({"reviewer"}), permissions=frozenset()
    )
    assert perm_only.is_allowed(no_perms) is False
    assert perm_and_role.is_allowed(no_perms) is False
