# Agents, threads, and streaming

`simple_module_ai` provides a generic agentic backend on top of Pydantic AI 2.x.
Consuming modules own their domain tools, prompts, dependencies, and frontend
chat UI; `simple_module_ai` owns model tier routing, agent registration,
permission-gated toolsets, server-side multi-tenant thread persistence,
human-in-the-loop (HITL) tool approvals, usage guardrails, turn metering, and
TanStack AI (AG-UI) SSE streaming.

For a complete catalogue of all 14 extension points, security invariants, and
best practices — backed by the runnable `examples/geowiki_demo/` sample module —
see [extending.md](extending.md).

## 1. Registering an agent (`AgentRegistry`)

Register agents during your module's `on_startup(app)` hook via
`sm_ai.contracts.register_agent(app, definition)`. The registry lives on
`app.state.sm_ai` (never a process global, so test apps stay isolated).

```python
from pydantic_ai import Agent
from sm_ai.contracts import AgentDefinition, AiRequestContext, register_agent

assistant = Agent(instructions="You are a helpful domain assistant.")

async def build_deps(ctx: AiRequestContext) -> MyDeps:
    return MyDeps(tenant_id=ctx.tenant_id, user_id=ctx.user_id, meta=ctx.request_metadata)

async def check_scope(ctx: AiRequestContext, scope_type: str | None, scope_id: str | None) -> bool:
    if scope_type is None:
        return True
    return await user_can_access_scope(ctx.session, ctx.user_id, scope_type, scope_id)

register_agent(
    app,
    AgentDefinition(
        id="my_module.assistant",
        title="Assistant",
        agent=assistant,
        deps_factory=build_deps,
        tier="chat",  # "chat" | "fast" | "vision" (fast/vision fall back to chat)
        required_permissions=("my_module.ai",),
        required_roles=("editor", "admin"),  # OR semantics when non-empty
        authorize_scope=check_scope,
        attachment_resolver=resolve_domain_ref,
    ),
)
```

Background Celery workers that never boot the FastAPI app pass their
`AgentDefinition` (or Pydantic AI `Agent`) directly to `run_agent(...)` or
`stream_agent(...)`.

## 2. Role- and permission-gated toolsets (`PermissionedToolset`)

Wrap any Pydantic AI `AbstractToolset` with `PermissionedToolset` so
unauthorized tools are **omitted from the tool schemas sent to the LLM** and
re-checked at invocation time (`ToolPermissionError`).

```python
from pydantic_ai.toolsets import FunctionToolset
from sm_ai.contracts import PermissionedToolset, ToolPolicy

tools = FunctionToolset()

@tools.tool_plain
def read_record(record_id: str) -> str: ...

@tools.tool_plain
def approve_record(record_id: str) -> str: ...

gated = PermissionedToolset(
    wrapped=tools,
    policies={
        "read_record": ToolPolicy(roles=("labeler", "reviewer")),
        "approve_record": ToolPolicy(
            roles=("reviewer",),
            permissions=("records.approve",),
            requires_approval=True,
        ),
    },
    context=lambda ctx: ctx.deps.ai_context,
)
```

- `permissions` uses **AND** semantics; `roles` uses **OR** semantics when non-empty.
- Setting `requires_approval=True` integrates with Pydantic AI's
  `ApprovalRequired` / `DeferredToolRequests` flow.

## 3. Server-side `ThreadStore` & retention

`ai_threads` and `ai_messages` are multi-tenant SQLModel tables guarded by
`sm_ai.core.tenancy` (fail-closed `TenantUnbound`).

- **Server-owned history:** Clients never supply authoritative history. When a
  `@tanstack/ai-react` `useChat` client posts `{ messages: [...] }`, all prior
  messages are discarded and history is loaded exclusively from `ThreadStore`.
- **One active run per thread:** `claim_run` atomically transitions `idle` ->
  `running` (or `awaiting_approval` -> `running`). Concurrent turns fail with
  `409 thread_busy`.
- **Binary image stripping:** Inline/resolved image bytes are stripped before
  DB writes and stored as `{kind: "image_omitted", media_type, sha256, size_bytes, ref}`.
- **Hard delete & retention:** `DELETE /api/ai/threads/{thread_id}` immediately
  deletes the thread and cascades `ai_messages`. `purge_expired_threads(session)`
  (and the optional Celery beat task `ai.purge_expired_threads`) purges idle
  threads older than `thread_retention_days` (`0` disables expiry).

## 4. TanStack AI (AG-UI) SSE streaming

`POST /api/ai/threads/{thread_id}/messages` streams `text/event-stream` using
`TanStackEventEncoder` (`RUN_STARTED`, `TEXT_MESSAGE_START/CONTENT/END`,
`TOOL_CALL_START/ARGS/END/RESULT`, `CUSTOM`, `RUN_FINISHED`, `RUN_ERROR`, plus
`: ping` keep-alives every 15s).

Tools can emit consumer domain events (e.g. map highlights) during streaming via
`ctx.custom_events.emit("map.highlight", {"id": 42})`, which arrive as AG-UI
`CUSTOM` chunks.

## 5. Human-in-the-loop (HITL) approvals

When a tool with `requires_approval=True` is invoked:

1. The run pauses, persists server-owned pending state (`run_id`, `tool_call_id`,
   tool name, args) on `ai_threads`, transitions status to `awaiting_approval`,
   and finishes the stream with `finishReason: "tool_approval"` plus a
   `tool-approval` `CUSTOM` chunk.
2. The frontend resumes by posting `{"resume": {"runId": "...", "toolCallId": "...", "approved": true}}`
   (or `approved: false` with optional `reason`) to the same
   `POST /api/ai/threads/{thread_id}/messages` endpoint.
3. Forged or mismatched `runId` / `toolCallId` payloads — or resumes on an
   `idle` thread — are rejected with `409 approval_invalid` and never execute.
4. **Billing:** New user turns charge 1 `ai.requests` unit in-handler (refunded
   on setup/provider failure before output is streamed). Verified HITL resumes
   charge **0** additional units.

## 6. Multimodal `attachment_resolver` & guardrails

Turns accept either inline base64 images (`image/png`, `image/jpeg`,
`image/webp`, capped by `max_attachment_bytes` and `max_attachments_per_turn`)
or consumer file references (`{"type": "ref", "ref": "..."}`) resolved and
authorized server-side through `AgentDefinition.attachment_resolver(ctx, ref)`.

Per-turn guardrails are configured in Admin Settings (`/ai/`) and clamped per
agent: `agent_max_requests` (default 12), `agent_max_tokens` (default 32,000),
and `agent_request_timeout_seconds` (default 120s). Cancellation via
`POST /api/ai/threads/{thread_id}/cancel` writes `cancel_requested_at` in the DB
(cross-replica safe) and triggers the local `CancellationToken` fast-path.
