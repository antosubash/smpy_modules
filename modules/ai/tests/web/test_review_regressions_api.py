"""HTTP API regression tests: SQLite write tools, attachment 422s, and approval metadata."""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator
from pathlib import Path

from pydantic_ai import Agent, ModelMessage, RunContext
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import FunctionToolset
from sm_ai.contracts import (
    AgentDefinition,
    AiRequestContext,
    PermissionedToolset,
    ToolPolicy,
    register_agent,
)
from sm_ai.core.settings import AiSettings
from sqlalchemy import text

from tests.support.agent_api_app import (
    FakeBillingUsage,
    agent_api_app,
    parse_sse_events,
    user_headers,
)

_PNG_1X1_B64 = base64.b64encode(
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02"
    b"\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00"
    b"\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
).decode("ascii")


async def test_sqlite_file_db_write_tool_commits_without_locking_thread_history(
    tmp_path: Path,
) -> None:
    """A tool flushing domain writes on context.session must not lock SessionThreadStoreAdapter."""
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'agent_write.db'}"
    step = 0

    async def _stream_fn(
        _m: list[ModelMessage], _i: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal step
        step += 1
        if step == 1:
            yield {
                0: DeltaToolCall(
                    name="write_note", json_args='{"note":"hi"}', tool_call_id="tc1"
                )
            }
        else:
            yield "Saved note."

    ag: Agent[AiRequestContext, str] = Agent(FunctionModel(stream_function=_stream_fn))

    @ag.tool
    async def write_note(ctx: RunContext[AiRequestContext], note: str) -> str:
        await ctx.deps.session.execute(
            text("CREATE TABLE IF NOT EXISTS domain_notes (body TEXT NOT NULL)")
        )
        await ctx.deps.session.execute(
            text("INSERT INTO domain_notes (body) VALUES (:body)"), {"body": note}
        )
        await ctx.deps.session.flush()
        return f"wrote:{note}"

    async with agent_api_app(database_url=db_url) as (app, client):
        register_agent(
            app, AgentDefinition(id="writer", title="Writer", agent=ag, deps_factory=lambda c: c)
        )
        h = user_headers("u1", tenant="t1")
        tid = (
            await client.post("/api/ai/threads", json={"agent_id": "writer"}, headers=h)
        ).json()["id"]

        resp = await client.post(
            f"/api/ai/threads/{tid}/messages", json={"content": "save hi"}, headers=h
        )
        assert resp.status_code == 200
        events = parse_sse_events(resp.text)
        assert events[-1]["type"] == "RUN_FINISHED"

        detail = (await client.get(f"/api/ai/threads/{tid}", headers=h)).json()
        assert detail["status"] == "idle"
        assert len(detail["messages"]) >= 2

        async with app.state.sm.db.session_factory() as check_session:
            result = await check_session.execute(text("SELECT body FROM domain_notes"))
            assert result.scalars().all() == ["hi"]


async def test_invalid_attachments_return_422_and_refund_charge() -> None:
    usage = FakeBillingUsage(limit=10)
    settings = AiSettings(max_attachment_bytes=64, max_attachments_per_turn=2)
    async with agent_api_app(billing_usage=usage, ai_settings=settings) as (app, client):
        register_agent(
            app,
            AgentDefinition(
                id="chat",
                title="Chat",
                agent=Agent(TestModel(custom_output_text="ok")),
                deps_factory=lambda c: c,
            ),
        )
        h = user_headers("u1", tenant="t1")
        tid = (await client.post("/api/ai/threads", json={"agent_id": "chat"}, headers=h)).json()[
            "id"
        ]

        cases = [
            # Invalid MIME
            [{"kind": "inline", "mediaType": "application/pdf", "data": _PNG_1X1_B64}],
            # Malformed base64
            [{"kind": "inline", "mediaType": "image/png", "data": "!!!not-base64!!!"}],
            # Oversized image (> 64 bytes)
            [
                {
                    "kind": "inline",
                    "mediaType": "image/png",
                    "data": base64.b64encode(b"x" * 100).decode(),
                }
            ],
            # Too many images (> 2)
            [{"kind": "inline", "mediaType": "image/png", "data": _PNG_1X1_B64}] * 3,
            # Disabled file ref (no attachment_resolver configured)
            [{"kind": "ref", "ref": "doc-123"}],
        ]
        for attachments in cases:
            resp = await client.post(
                f"/api/ai/threads/{tid}/messages",
                json={"content": "check", "attachments": attachments},
                headers=h,
            )
            assert resp.status_code == 422, resp.text
            assert resp.json()["detail"] == "invalid_attachment"

        assert usage.used == 0
        assert len(usage.refunds) == len(cases)
        detail = (await client.get(f"/api/ai/threads/{tid}", headers=h)).json()
        assert detail["status"] == "idle"


async def test_valid_inline_png_with_media_type_alias_succeeds_without_refund() -> None:
    usage = FakeBillingUsage(limit=10)
    settings = AiSettings(max_attachment_bytes=1024, max_attachments_per_turn=2)
    async with agent_api_app(billing_usage=usage, ai_settings=settings) as (app, client):
        register_agent(
            app,
            AgentDefinition(
                id="chat",
                title="Chat",
                agent=Agent(TestModel(custom_output_text="seen")),
                deps_factory=lambda c: c,
            ),
        )
        h = user_headers("u1", tenant="t1")
        tid = (await client.post("/api/ai/threads", json={"agent_id": "chat"}, headers=h)).json()[
            "id"
        ]
        resp = await client.post(
            f"/api/ai/threads/{tid}/messages",
            json={
                "content": "describe image",
                "attachments": [{"kind": "inline", "mediaType": "image/png", "data": _PNG_1X1_B64}],
            },
            headers=h,
        )
        assert resp.status_code == 200, resp.text
        events = parse_sse_events(resp.text)
        assert events[-1]["type"] == "RUN_FINISHED"
        assert usage.used == 1
        assert usage.refunds == []


async def test_approval_metadata_persists_across_reload() -> None:
    async def _stream_fn(
        _m: list[ModelMessage], _i: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        yield {0: DeltaToolCall(name="drop", json_args='{"id":"9"}', tool_call_id="tc-meta")}

    raw: FunctionToolset[AiRequestContext] = FunctionToolset()

    @raw.tool_plain
    def drop(id: str) -> str:
        return id

    expected_meta = {"risk": "high", "reason": "irreversible"}
    gated = PermissionedToolset(
        wrapped=raw,
        policies={"drop": ToolPolicy(requires_approval=True, approval_metadata=expected_meta)},
        context=lambda ctx: ctx.deps,
    )
    async with agent_api_app() as (app, client):
        register_agent(
            app,
            AgentDefinition(
                id="ops",
                title="Ops",
                agent=Agent(model=FunctionModel(stream_function=_stream_fn), toolsets=[gated]),
                deps_factory=lambda c: c,
            ),
        )
        h = user_headers("u1", tenant="t1")
        tid = (await client.post("/api/ai/threads", json={"agent_id": "ops"}, headers=h)).json()[
            "id"
        ]
        resp = await client.post(
            f"/api/ai/threads/{tid}/messages", json={"content": "drop 9"}, headers=h
        )
        assert resp.status_code == 200
        detail = (await client.get(f"/api/ai/threads/{tid}", headers=h)).json()
        assert detail["status"] == "awaiting_approval"
        assert detail["pending_approvals"][0]["metadata"] == expected_meta
