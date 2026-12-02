"""Integration tests for HITL tool approval pause, forged resume, approve, and deny."""

from __future__ import annotations

from collections.abc import AsyncIterator

from pydantic_ai import Agent, ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.toolsets import FunctionToolset
from sm_ai.contracts import (
    AgentDefinition,
    AiRequestContext,
    PermissionedToolset,
    ToolPolicy,
    register_agent,
)

from tests.support.agent_api_app import (
    FakeBillingUsage,
    agent_api_app,
    parse_sse_events,
    user_headers,
)


def _hitl_agent(executed: list[str]) -> AgentDefinition[AiRequestContext]:
    async def _stream_fn(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        if any(
            getattr(p, "part_kind", None) == "tool-return"
            for m in messages
            for p in getattr(m, "parts", ())
        ):
            yield "Handled."
            return
        yield {
            0: DeltaToolCall(
                name="delete_item",
                json_args='{"item_id": "42"}',
                tool_call_id="tc-1",
            )
        }

    raw_toolset: FunctionToolset[AiRequestContext] = FunctionToolset()

    @raw_toolset.tool_plain
    def delete_item(item_id: str) -> str:
        executed.append(item_id)
        return f"deleted:{item_id}"

    gated = PermissionedToolset(
        wrapped=raw_toolset,
        policies={"delete_item": ToolPolicy(requires_approval=True)},
        context=lambda ctx: ctx.deps,
    )
    return AgentDefinition(
        id="ops",
        title="Ops",
        agent=Agent(model=FunctionModel(stream_function=_stream_fn), toolsets=[gated]),
        deps_factory=lambda ctx: ctx,
    )


async def test_hitl_approval_pause_forged_resume_approve_and_single_billing_charge():
    """HITL pause -> forged resume 409 -> valid approve -> executes once, billed once."""
    executed: list[str] = []
    usage = FakeBillingUsage(limit=5)

    async with agent_api_app(billing_usage=usage) as (app, client):
        register_agent(app, _hitl_agent(executed))
        h = user_headers("u1", tenant="t1")
        tid = (await client.post("/api/ai/threads", json={"agent_id": "ops"}, headers=h)).json()[
            "id"
        ]

        # Forged resume while thread is idle -> 409 approval_invalid, 0 charges
        idle_resume = await client.post(
            f"/api/ai/threads/{tid}/messages",
            json={"resume": {"runId": "fake-run", "toolCallId": "tc-1", "approved": True}},
            headers=h,
        )
        assert idle_resume.status_code == 409
        assert idle_resume.json()["detail"] == "approval_invalid"
        assert len(usage.charges) == 0

        # Turn 1 pauses for approval (charges 1 unit)
        r1 = await client.post(
            f"/api/ai/threads/{tid}/messages", json={"content": "delete 42"}, headers=h
        )
        assert r1.status_code == 200
        events1 = parse_sse_events(r1.text)
        assert events1[-1]["type"] == "RUN_FINISHED"
        assert events1[-1]["finishReason"] == "tool_approval"
        assert executed == []
        assert len(usage.charges) == 1

        detail = (await client.get(f"/api/ai/threads/{tid}", headers=h)).json()
        assert detail["status"] == "awaiting_approval"
        assert len(detail["pending_approvals"]) == 1
        pending = detail["pending_approvals"][0]
        assert pending["toolCallId"] == "tc-1"
        run_id = pending["runId"]

        # Forged resume with wrong runId -> 409 approval_invalid
        bad_run = await client.post(
            f"/api/ai/threads/{tid}/messages",
            json={"resume": {"runId": "wrong-run", "toolCallId": "tc-1", "approved": True}},
            headers=h,
        )
        assert bad_run.status_code == 409
        assert bad_run.json()["detail"] == "approval_invalid"
        assert executed == []

        # Forged resume with unknown toolCallId -> 409 approval_invalid
        bad_tc = await client.post(
            f"/api/ai/threads/{tid}/messages",
            json={"resume": {"runId": run_id, "toolCallId": "tc-forged", "approved": True}},
            headers=h,
        )
        assert bad_tc.status_code == 409
        assert executed == []

        # Valid approve resume -> executes tool, finishes turn, NO second billing charge
        r2 = await client.post(
            f"/api/ai/threads/{tid}/messages",
            json={"resume": {"runId": run_id, "toolCallId": "tc-1", "approved": True}},
            headers=h,
        )
        assert r2.status_code == 200
        events2 = parse_sse_events(r2.text)
        assert events2[-1]["type"] == "RUN_FINISHED"
        assert events2[-1]["finishReason"] == "stop"
        assert executed == ["42"]
        assert len(usage.charges) == 1

        detail_after = (await client.get(f"/api/ai/threads/{tid}", headers=h)).json()
        assert detail_after["status"] == "idle"
        assert detail_after["pending_approvals"] == []


async def test_hitl_approval_deny_skips_tool_execution_and_completes():
    """Denying a pending tool call skips execution, completes turn, and charges once."""
    executed: list[str] = []
    usage = FakeBillingUsage(limit=5)

    async with agent_api_app(billing_usage=usage) as (app, client):
        register_agent(app, _hitl_agent(executed))
        h = user_headers("u1", tenant="t1")
        tid = (await client.post("/api/ai/threads", json={"agent_id": "ops"}, headers=h)).json()[
            "id"
        ]

        r1 = await client.post(
            f"/api/ai/threads/{tid}/messages", json={"content": "delete 42"}, headers=h
        )
        assert r1.status_code == 200
        detail = (await client.get(f"/api/ai/threads/{tid}", headers=h)).json()
        run_id = detail["pending_approvals"][0]["runId"]

        r2 = await client.post(
            f"/api/ai/threads/{tid}/messages",
            json={
                "resume": {
                    "runId": run_id,
                    "toolCallId": "tc-1",
                    "approved": False,
                    "reason": "Keep this record",
                }
            },
            headers=h,
        )
        assert r2.status_code == 200
        events2 = parse_sse_events(r2.text)
        assert events2[-1]["type"] == "RUN_FINISHED"
        assert events2[-1]["finishReason"] == "stop"
        assert executed == []
        assert len(usage.charges) == 1
        assert (await client.get(f"/api/ai/threads/{tid}", headers=h)).json()["status"] == "idle"
