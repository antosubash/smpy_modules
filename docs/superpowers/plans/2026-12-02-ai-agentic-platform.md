# `simple_module_ai` Extensible Agentic Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Evolve `simple_module_ai` into a generic, extensible agentic backend on Pydantic AI 2.x with multi-tier model slots, unified Admin Settings UI, server-side multi-tenant Thread Store, role-gated tools with HITL approvals, and TanStack AI (AG-UI) SSE streaming.

**Architecture:** Four clean layers inside `modules/ai/sm_ai/`: (1) expanded `AiSettings` + Settings UI for `chat`/`fast`/`vision`/`embeddings` tiers and guardrails, (2) fail-closed multi-tenant SQLModel `ThreadStore` (`ai_threads`, `ai_messages`) with image-stripping serialization and retention cleanup, (3) web-app `AgentRegistry` + `PermissionedToolset` + Pydantic AI 2.x `runtime` + zero-dep `TanStackEventEncoder`, and (4) authenticated/CSRF-protected `/api/ai/agents` & `/api/ai/threads/*` HTTP endpoints with in-handler billing metering. Tracks 1, 2, and 3 touch disjoint files and execute in parallel; Track 4 integrates them.

**Tech Stack:** Python 3.12/3.14, FastAPI, SQLModel, Alembic, Pydantic AI 2.53+, React + TypeScript + Inertia.js, Vitest, Pytest.

**Spec:** `docs/superpowers/specs/2026-12-02-ai-agentic-platform-design.md`

## Global Constraints

- **Worktree:** `/home/anto/worktrees/smpy_modules/feat-ai-agentic-platform` (branch `feat/ai-agentic-platform`); never edit `/home/anto/Repos/smpy_modules`.
- **300-line file cap:** Every `.py`, `.ts`, and `.tsx` file under `modules/ai/` must stay strictly `< 300` lines (`scripts/check_file_size.py`).
- **Type checking:** `sm_ai/contracts/` and cross-module callers must pass `basedpyright` (`sqlmodel.col()` for SQLModel queries).
- **Hardcoded strings:** Permissions, routes, module deps, and Inertia pages must be named constants (`scripts/check_hardcoded_strings.py`).
- **i18n:** Every new UI string must exist in both `modules/ai/sm_ai/locales/en.json` and `de.json` (`scripts/check_locales.py`).
- **No `==` framework pins** in `modules/ai/pyproject.toml`.
- **Backwards compatibility:** Existing `resolve_model()`, `resolve_embedder()`, `embedding_dim()`, `status()`, `call()`, `RequiresAiRequest`, `consume_requests` and `modules/images` tests must remain unbroken.
- **Migrations:** Revisions live in `host/migrations/versions/` with `branch_labels = ("ai",)` on the first `ai` revision, single head, passing `alembic check` on SQLite and Postgres.
- **Targeted tests only during implementation:** Never run `make test-py` or full E2E while implementing tasks; run only targeted `uv run pytest <path>` and `npx vitest run <file>`.

## Review Focus

1. **Client history spoofing on `POST /api/ai/threads/{thread_id}/messages`:** Client sends tampered prior assistant/tool messages in `messages[]`; endpoint must discard all prior client messages and load history exclusively from `ThreadStore`. (Tested in Task 3 & Task 4)
2. **Unauthorized tool invocation & schema leakage:** Labeler calls an agent whose toolset includes a reviewer-only tool; tool must be omitted from LLM tool definitions AND rejected if invoked directly. (Tested in Task 3)
3. **Forged or mismatched HITL approval resume:** Client submits a `resume` payload with an unknown `tool_call_id` or wrong `run_id`, or while thread status is `"idle"`; endpoint must reject with `409 approval_invalid` and never execute the tool. (Tested in Task 3 & Task 4)
4. **Concurrent turn race & double-charging on resume:** Two concurrent `POST /messages` on the same thread must fail the second with `409 thread_busy`; resuming an `awaiting_approval` turn must NOT charge a second `ai.requests` billing unit. (Tested in Task 2 & Task 4)
5. **Unconfigured `fast`/`vision` fallback & secret rotation:** Resolving `tier="fast"` or `tier="vision"` when unconfigured must seamlessly use `chat`; `fast_api_key` and `vision_api_key` must be encrypted as `enc:v2:` and listed in `scripts/reencrypt_support.py`. (Tested in Task 1)

---

### Task 1 (Parallel Track A): Model Tiers (`fast`, `vision`), Guardrails & Admin Settings UI

**Files:**
- Modify: `modules/ai/sm_ai/core/constants.py`
- Modify: `modules/ai/sm_ai/core/settings.py`
- Modify: `modules/ai/sm_ai/connections/resolve.py`
- Modify: `modules/ai/sm_ai/connections/discovery.py`
- Modify: `modules/ai/sm_ai/connections/base_url.py`
- Modify: `modules/ai/sm_ai/contracts/status.py`
- Modify: `modules/ai/sm_ai/contracts/call.py`
- Modify: `modules/ai/sm_ai/contracts/schemas.py`
- Modify: `modules/ai/sm_ai/web/service.py`
- Modify: `modules/ai/sm_ai/web/endpoints/api.py`
- Create: `modules/ai/sm_ai/ui/components/GuardrailsCard.tsx`
- Modify: `modules/ai/sm_ai/ui/utils/api.ts`
- Modify: `modules/ai/sm_ai/pages/Settings.tsx`
- Modify: `modules/ai/sm_ai/locales/en.json`
- Modify: `modules/ai/sm_ai/locales/de.json`
- Modify: `scripts/reencrypt_support.py`
- Test: `modules/ai/tests/core/test_settings.py`, `modules/ai/tests/connections/test_resolve.py`, `modules/ai/tests/core/test_status.py`, `modules/ai/tests/core/test_call.py`, `modules/ai/tests/web/test_ai_api.py`, `modules/ai/sm_ai/ui/components/GuardrailsCard.test.tsx`

**Interfaces:**
- Produces:
  - `ModelTier = Literal["chat", "fast", "vision"]` in `sm_ai.core.constants`
  - `SLOT_FAST = "fast"`, `SLOT_VISION = "vision"`, `TEST_SLOTS = ("chat", "fast", "vision", "embedding")`
  - `SECRET_FIELDS = frozenset({"chat_api_key", "fast_api_key", "vision_api_key", "embedding_api_key"})`
  - `AiSettings` fields: `fast_{provider,model,base_url,api_key}`, `vision_{provider,model,base_url,api_key}`, `agent_max_requests: int = 12`, `agent_max_tokens: int = 32_000`, `agent_request_timeout_seconds: int = 120`, `thread_retention_days: int = 90`, `max_attachment_bytes: int = 4 * 1024 * 1024`, `max_attachments_per_turn: int = 4`
  - `resolve.build_chat_model(settings, model_name=None, *, tier: ModelTier = "chat", max_retries=None) -> Model` (transparently falls back `fast`/`vision` -> `chat` when unconfigured)
  - `status()` returns `AiStatus` (`chat`, `fast`, `vision`, `embedding`)
  - `call(..., tier: ModelTier = "chat")`

- [ ] **Step 1: Add constants, `AiSettings` tier + guardrail fields, and `reencrypt_support.TARGETS`**
  Update `constants.py`, `settings.py` (with tolerant validators matching `_stored_dim_tolerated`), and `scripts/reencrypt_support.py` (`"sm_ai": ("chat_api_key", "fast_api_key", "vision_api_key", "embedding_api_key")`).
- [ ] **Step 2: Implement tier resolution + fallback in `resolve.py`, `discovery.py`, `base_url.py`, `status.py`, `call.py`**
  When `tier in ("fast", "vision")` and `getattr(settings, f"{tier}_provider").strip() == ""` and `getattr(settings, f"{tier}_model").strip() == ""`, fall back to `SLOT_CHAT`. Update `test_connection` and `list_models` in `web/endpoints/api.py` to support `fast` and `vision` slots.
- [ ] **Step 3: Extend `schemas.py` and `web/service.py`**
  Add `fast_*`, `vision_*`, `has_fast_api_key`, `has_vision_api_key`, `clear_fast_api_key`, `clear_vision_api_key`, and guardrail fields with bounds validation (`>= 1` for limits/timeout, `>= 0` for `thread_retention_days`).
- [ ] **Step 4: Update Settings UI (`GuardrailsCard.tsx`, `Settings.tsx`, `api.ts`, `en.json`, `de.json`)**
  Keep `Settings.tsx` strictly `< 300` lines (extract slot state helper if needed). Render Chat, Fast (optional), Vision (optional), Embeddings, Agent Guardrails, and Network cards.
- [ ] **Step 5: Run targeted tests**
  Run: `uv run pytest modules/ai/tests/core/ modules/ai/tests/connections/ modules/ai/tests/web/test_ai_api.py modules/ai/tests/web/test_ai_base_url_api.py scripts/tests/test_reencrypt_secrets.py -v` and `npx vitest run modules/ai/`.
- [ ] **Step 6: Commit**
  `git commit -m "feat(ai): add fast/vision model tiers, agent guardrails, and unified settings UI"`

---

### Task 2 (Parallel Track B): Tenancy Guard, Thread Store Models, SQLModel Store, Retention & Migrations

**Files:**
- Create: `modules/ai/sm_ai/core/tenancy/__init__.py`
- Create: `modules/ai/sm_ai/core/tenancy/_guard.py`
- Create: `modules/ai/sm_ai/core/tenancy/bind.py`
- Create: `modules/ai/sm_ai/models/__init__.py`
- Create: `modules/ai/sm_ai/models/thread.py`
- Create: `modules/ai/sm_ai/threads/__init__.py`
- Create: `modules/ai/sm_ai/threads/protocol.py`
- Create: `modules/ai/sm_ai/threads/serialization.py`
- Create: `modules/ai/sm_ai/threads/store.py`
- Create: `modules/ai/sm_ai/threads/retention.py`
- Create: `modules/ai/sm_ai/tasks.py`
- Create: `modules/ai/sm_ai/task_config.py`
- Create: `host/migrations/versions/<rev>_ai_threads.py` (autogenerated via `alembic revision --autogenerate`, `branch_labels = ("ai",)`)
- Test: `modules/ai/tests/threads/test_serialization.py`, `modules/ai/tests/threads/test_store.py`, `modules/ai/tests/threads/test_retention.py`

**Interfaces:**
- Produces:
  - `sm_ai.core.tenancy`: `bind_admin`, `tenant_scope`, `all_tenants`, `install_tenant_guard`, `TenantUnbound` (mirroring `sm_events.core.tenancy`)
  - `sm_ai.models.thread`: `AiThread`, `AiMessage` (`MultiTenantMixin`, `ai_threads` and `ai_messages` tables)
  - `sm_ai.threads.protocol`: `ThreadStatus = Literal["idle", "running", "awaiting_approval"]`, `PendingApproval`, `ThreadRecord`, `MessageRecord`, `ThreadStore` (Protocol)
  - `sm_ai.threads.serialization`: `serialize_messages(messages) -> list[dict]`, `deserialize_messages(payloads) -> list[ModelMessage]` (strips binary `BinaryContent` image bytes into `{kind: "image_omitted", media_type, sha256, size_bytes, ref}`)
  - `sm_ai.threads.store`: `SqlModelThreadStore` (atomic `claim_run`, `finish_run`, `pause_for_approval`, `request_cancel`, `is_cancel_requested`, `append_messages`, `load_history`, `list_threads`, `get_thread`, `create_thread`, `delete_thread`)
  - `sm_ai.threads.retention`: `purge_expired_threads(session, *, older_than_days: int | None = None) -> int`

- [ ] **Step 1: Add fail-closed `sm_ai/core/tenancy/`**
  Copy/adapt `sm_events/core/tenancy/` for `sm_ai` (respecting `parity_tenancy.py` conventions).
- [ ] **Step 2: Create `AiThread` and `AiMessage` SQLModel tables in `sm_ai/models/thread.py`**
  Include `cancel_requested_at: datetime | None`, `pending_approval_json: dict | None`, `total_input_tokens`, `total_output_tokens`, `total_requests`, unique constraint on `(thread_id, seq)`, cascade delete on `ai_messages.thread_id`.
- [ ] **Step 3: Implement `serialization.py`, `protocol.py`, `store.py`, `retention.py`, and optional `tasks.py`**
  Ensure atomic status transitions (`idle` -> `running`, `awaiting_approval` -> `running`) return `ThreadBusyError` on race, and `serialize_messages` strips raw binary image payloads before DB writes.
- [ ] **Step 4: Generate and verify Alembic migration**
  Generate `host/migrations/versions/<rev>_ai_threads.py` with `branch_labels = ("ai",)` (import `sm_ai.models` in `host/migrations/env.py` if needed) and verify `uv run --project host alembic -c host/alembic.ini upgrade head && uv run --project host alembic -c host/alembic.ini check` on SQLite.
- [ ] **Step 5: Run targeted tests**
  Run: `uv run pytest modules/ai/tests/threads/ -v`.
- [ ] **Step 6: Commit**
  `git commit -m "feat(ai): add multi-tenant Thread Store, message serialization, retention, and migration"`

---

### Task 3 (Parallel Track C): Agent Registry, `PermissionedToolset`, Agent Runtime & TanStack AI SSE Encoder

**Files:**
- Create: `modules/ai/sm_ai/agents/__init__.py`
- Create: `modules/ai/sm_ai/agents/types.py`
- Create: `modules/ai/sm_ai/agents/registry.py`
- Create: `modules/ai/sm_ai/agents/toolset.py`
- Create: `modules/ai/sm_ai/agents/attachments.py`
- Create: `modules/ai/sm_ai/agents/runtime.py`
- Create: `modules/ai/sm_ai/streaming/__init__.py`
- Create: `modules/ai/sm_ai/streaming/tanstack.py`
- Create: `modules/ai/sm_ai/streaming/payload.py`
- Test: `modules/ai/tests/agents/test_registry.py`, `modules/ai/tests/agents/test_toolset.py`, `modules/ai/tests/agents/test_runtime.py`, `modules/ai/tests/streaming/test_tanstack.py`, `modules/ai/tests/streaming/test_payload.py`

**Interfaces:**
- Produces:
  - `sm_ai.agents.types`: `AiRequestContext`, `AgentDefinition[DepsT]`, `AiRunResult`, `AttachmentInput`, `CustomEventEmitter`, `ApprovalDecision`, `AgentRuntimeError` (stable error codes: `ai_not_configured`, `quota_exceeded`, `usage_limit_exceeded`, `thread_busy`, `approval_invalid`, `cancelled`, `ai_error`)
  - `sm_ai.agents.registry`: `AgentRegistry`, `register_agent(app, definition)`, `get_agent(app, agent_id)`, `list_permitted_agents(app, context)`
  - `sm_ai.agents.toolset`: `ToolPolicy(permissions=(), roles=(), requires_approval=False)`, `PermissionedToolset(inner, policies, context)` (filters tools before LLM sees them, re-checks on call, raises `ApprovalRequired` when policy requires approval)
  - `sm_ai.agents.attachments`: `resolve_attachments(inputs, *, context, resolver, max_bytes, max_count) -> list[BinaryContent]`
  - `sm_ai.agents.runtime`: `run_agent(definition_or_agent, prompt, *, context, store=None, thread_id=None, tier=None, attachments=(), resume=None, custom_events=None) -> AiRunResult` and `stream_agent(...) -> AsyncIterator[dict[str, Any]]` (handles `UsageLimits`, `DeferredToolRequests`/`DeferredToolResults`, DB+local cancellation)
  - `sm_ai.streaming.tanstack`: `TanStackEventEncoder` (`encode_sse(chunk) -> str`, `format_keepalive() -> str`, `encode_stream(chunks, keepalive_seconds=15.0) -> AsyncIterator[str]`) emitting AG-UI `StreamChunk` events (`RUN_STARTED`, `TEXT_MESSAGE_START/CONTENT/END`, `TOOL_CALL_START/ARGS/END/RESULT`, `CUSTOM`, `RUN_FINISHED`, `RUN_ERROR`)
  - `sm_ai.streaming.payload`: `parse_turn_payload(body: dict[str, Any]) -> ParsedTurn` (handles both `@tanstack/ai-react` `useChat` `{ messages, resume, data, runId, parentRunId }` — discarding all prior client messages — and minimal `{ content, attachments, request_metadata }` / `{ resume }`)

- [ ] **Step 1: Implement `agents/types.py`, `agents/registry.py`, `agents/attachments.py`**
- [ ] **Step 2: Implement `PermissionedToolset` in `agents/toolset.py`**
  Verify with tests that unauthorized tools are hidden from `get_tools()` AND blocked in `call_tool()`, and `requires_approval=True` raises `ApprovalRequired`.
- [ ] **Step 3: Implement `streaming/payload.py` and `streaming/tanstack.py`**
  Pin AG-UI / TanStack AI SSE event names and `tool-approval` `CUSTOM` interrupt payload format.
- [ ] **Step 4: Implement `agents/runtime.py` (`run_agent` & `stream_agent`)**
  Wire Pydantic AI 2.53.0 `iter()` / `run_stream_events()`, `UsageLimits`, `DeferredToolRequests` / `DeferredToolResults`, `CancellationToken` + `store.is_cancel_requested()`, and `CustomEventEmitter`.
- [ ] **Step 5: Run targeted tests**
  Run: `uv run pytest modules/ai/tests/agents/ modules/ai/tests/streaming/ -v`.
- [ ] **Step 6: Commit**
  `git commit -m "feat(ai): add AgentRegistry, PermissionedToolset, agent runtime, and TanStack AI SSE encoder"`

---

### Task 4 (Integration): HTTP Endpoints, In-Handler Turn Metering, Module Wiring, Contracts & Docs

**Files:**
- Create: `modules/ai/sm_ai/metering/turns.py`
- Create: `modules/ai/sm_ai/web/endpoints/agents.py`
- Create: `modules/ai/sm_ai/web/endpoints/threads.py`
- Modify: `modules/ai/sm_ai/module.py`
- Modify: `modules/ai/sm_ai/contracts/__init__.py`
- Modify: `modules/ai/sm_ai/core/services.py`
- Modify: `modules/ai/docs/index.md`, `modules/ai/docs/architecture.md`, `modules/ai/docs/api-reference.md`
- Create: `modules/ai/docs/agents.md`
- Modify: `CHANGELOG.md`
- Test: `modules/ai/tests/web/test_agents_api.py`, `modules/ai/tests/web/test_threads_api.py`, `modules/ai/tests/web/test_streaming_api.py`

**Interfaces:**
- Consumes: Outputs of Tasks 1, 2, and 3.
- Produces:
  - HTTP routes under `/api/ai/`: `GET /agents`, `GET/POST /threads`, `GET/DELETE /threads/{thread_id}`, `POST /threads/{thread_id}/messages`, `POST /threads/{thread_id}/cancel`
  - Public exports in `sm_ai.contracts`: `ModelTier`, `AgentDefinition`, `AiRequestContext`, `AiRunResult`, `AttachmentInput`, `CustomEventEmitter`, `ApprovalDecision`, `AgentRuntimeError`, `PermissionedToolset`, `ToolPolicy`, `ThreadStore`, `ThreadRecord`, `MessageRecord`, `PendingApproval`, `register_agent`, `get_agent`, `run_agent`, `stream_agent`, `purge_expired_threads`

- [ ] **Step 1: Implement `metering/turns.py`**
  In-handler billing charge for new user turns (1 `ai.requests` unit; 0 on verified HITL `resume`), preserving billing's 402/409 envelopes and refunding if setup/provider fails before any SSE chunk is emitted.
- [ ] **Step 2: Implement `web/endpoints/agents.py` and `web/endpoints/threads.py`**
  Bind tenant via `sm_ai.core.tenancy.bind_admin`, build `AiRequestContext` from the authenticated principal, enforce `authorize_scope`, stream via `StreamingResponse(..., media_type="text/event-stream")`.
- [ ] **Step 3: Wire `module.py`, `core/services.py`, and `contracts/__init__.py`**
  Register `install_tenant_guard()`, attach `AgentRegistry` + `ThreadStore` + local cancellation map to `app.state.sm_ai`, include new routers behind `RequiresCsrf()`, and export public contracts cleanly under `basedpyright`.
- [ ] **Step 4: Write integration tests (`test_agents_api.py`, `test_threads_api.py`, `test_streaming_api.py`)**
  Cover: `useChat` history spoofing rejection, role-gated tools, HITL pause/approve/deny/forged-resume, concurrent `409 thread_busy`, non-double-charged resume billing, cross-tenant isolation, and cancellation.
- [ ] **Step 5: Update docs and `CHANGELOG.md`**, then run `make lint` and targeted tests.
- [ ] **Step 6: Commit**
  `git commit -m "feat(ai): wire agent/thread HTTP endpoints, turn metering, contracts, and docs"`
