# `simple_module_ai` — Extensible Agentic Backend Design

> **Status:** Draft for review (to be committed at `docs/superpowers/specs/2026-12-02-ai-agentic-platform-design.md` in a feature worktree once approved).

---

## 1. Intent & Why

GeoWiki v3 (`~/Repos/geowiki`) is preparing for a full AI integration across its satellite-imagery annotation workflows: data collection, delineating, validating, and annotating maps and imagery across multiple roles (**labeler**, **annotator**, **reviewer**). That integration spans both **small inline helpers** (quick suggestions, validations, classifications) and **full conversational, agentic interactions** inside the application.

Today, `simple_module_ai` (`modules/ai`) only resolves a single `chat` model and an `embeddings` model, exposes slot `status()`, and provides a single non-streaming, tool-free `call()`. It has no multi-tier model routing, no agent/tool runtime, no conversation persistence, no streaming transport, and no human-in-the-loop approval flow.

The goal of this design is to evolve `simple_module_ai` into a **thin, generic, extensible backend layer + unified Admin Settings UI** on top of **Pydantic AI (2.x)** so that GeoWiki — and any other SimpleModule app — builds only its domain operations (tools, prompts, domain context, and frontend UI) and never implements foundational AI infrastructure or downstream AI settings screens.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **Zero foundational AI plumbing in downstream apps:** Model resolution, streaming, server-side thread persistence, tool permission gating, human-in-the-loop approvals, token/step guardrails, metering, and error normalization all live in `simple_module_ai`.
- **Single Settings UI:** Admins configure model tiers, provider keys, network rules, and agent guardrails exclusively in `simple_module_ai`'s Settings page (`/ai/`).
- **TanStack AI-native streaming:** Built-in HTTP streaming speaks **TanStack AI's SSE protocol** (AG-UI wire format: `RUN_STARTED`, `TEXT_MESSAGE_*`, `TOOL_CALL_*`, `CUSTOM` interrupts/events, `RUN_FINISHED`, `RUN_ERROR`) so React frontends plug straight in with `@tanstack/ai-react` (`useChat` + `fetchServerSentEvents`).
- **Role-safe, approval-aware agents:** Tools declare required permissions/roles and approval requirements; unauthorized tools are never exposed to the model, and approval-required tools pause safely on the server until explicitly approved or denied.
- **Full backwards compatibility:** Existing contracts (`resolve_model`, `resolve_embedder`, `embedding_dim`, `status`, `call`, `RequiresAiRequest`, `consume_requests`) and existing consumers (`modules/images`) continue working unchanged.

### Non-Goals
- **No domain logic or prompts in `simple_module_ai`:** No GIS, map, or GeoWiki-specific code, tools, or prompts.
- **No chat UI components in `simple_module_ai`:** Downstream apps build their own workspace chat/assistant UI using `@tanstack/ai-react`. `simple_module_ai` ships only its Admin Settings UI.
- **No vector store, RAG pipeline, or long-term semantic memory engine** in this design (embeddings resolution stays as-is; long-term memory is a separate future concern).
- **No durable workflow engine (Temporal/DBOS):** Crash-mid-tool replay is out of scope; chat thread persistence and approval suspension are handled in the relational Thread Store.

### Anti-Goals (Failure Modes to Prevent)
- **Never trust client-submitted message history.** The browser sends only the new user message (or an approval decision referencing a server-issued `interrupt_id`/`tool_call_id`). History, cumulative usage, and pending approvals are always loaded from server-side storage.
- **Never leak tools across roles.** A labeler's agent run must never receive tool schemas for reviewer-only actions, even in the system/tool definition sent to the LLM.
- **Never execute an approval-required tool without server-verified approval** from an authorized user on that thread.
- **Never break single-slot deployments.** If an admin only configures `chat`, `fast` and `vision` transparently fall back to `chat`.

---

## 3. Architecture Overview

```
Downstream App (e.g. GeoWiki)
  ├── Registers named AgentDefinition(s) + toolsets + deps_factory + auth hook
  ├── Calls small inline helpers: sm_ai.contracts.call(..., tier="fast" | "vision")
  └── React UI (@tanstack/ai-react useChat + fetchServerSentEvents)
          │
          ▼  HTTP + SSE (AG-UI / TanStack AI wire format)
simple_module_ai (modules/ai)
  ├── Admin Settings UI (/ai/)  ──► AiSettings (SYSTEM-scope DB-backed, enc:v2 keys)
  │     ├── Model Tiers: chat (default), fast (optional), vision (optional), embeddings
  │     ├── Guardrails: max requests/run, max tokens/run, timeout, retention days
  │     └── Network: allow_private_base_url
  ├── Agent Registry            ──► Named AgentDefinition lookup + permission checks
  ├── Agent Runtime             ──► Pydantic AI 2.x wrapper:
  │     ├── Tier model resolution + UsageLimits + CancellationToken
  │     ├── Permission-filtered Toolset (per-request principal)
  │     ├── HITL Approval pause/resume (DeferredToolRequests / DeferredToolResults)
  │     └── Billing metering (ai.requests) + per-run/thread token accounting
  ├── Thread Store (SQLModel)   ──► ThreadStore protocol + built-in DB tables
  │     ├── ai_threads (MultiTenantMixin, user_id, agent_id, scope_type, scope_id, usage, pending_approval)
  │     └── ai_messages (MultiTenantMixin, thread_id, seq, serialized ModelMessage JSON, usage, run_id)
  └── TanStack AI SSE Adapter   ──► Translates Pydantic AI stream events <-> TanStack AI SSE
```

---

## 4. Detailed Design

### 4.1 Model Tiers & Unified Admin Settings

`AiSettings` (`DbBackedSettings`, SYSTEM-scope, hot-reloaded on save, `manage_url="/ai/"`) expands from 2 slots to **4 slots + guardrails**:

| Slot | Required? | Fallback | Purpose |
| --- | --- | --- | --- |
| `chat` | Default slot | None | General reasoning and default agent model |
| `fast` | Optional | Falls back to `chat` | Cheap/low-latency small inline helpers (suggestions, quick validations) |
| `vision` | Optional | Falls back to `chat` | Multimodal / map & satellite imagery inspection |
| `embeddings` | Optional | None | Vector embeddings (unchanged) |

Each new optional slot (`fast`, `vision`) carries the same 4 fields as `chat` (`<slot>_provider`, `<slot>_model`, `<slot>_base_url`, `<slot>_api_key`), encrypted with `enc:v2:` via `sm_ai.core.crypto`. Both `fast_api_key` and `vision_api_key` are registered in `scripts/reencrypt_secrets.py` (`reencrypt_support.TARGETS`).

**Guardrail settings (hot-reloaded, stored in `AiSettings`):**
- `agent_max_requests: int = 12` — max LLM round-trips per agent turn (`UsageLimits(request_limit=...)`).
- `agent_max_tokens: int = 32_000` — max total tokens per agent turn (`UsageLimits(total_tokens_limit=...)`).
- `agent_request_timeout_seconds: int = 120` — per-turn timeout.
- `thread_retention_days: int = 90` — default retention window (`0` = keep indefinitely) for thread cleanup.

**Contract updates (backwards-compatible):**
- `ModelTier = Literal["chat", "fast", "vision"]`
- `resolve_model(model_name: str | None = None, *, tier: ModelTier = "chat", max_retries: int | None = None) -> Model`
  - When `tier` is `"fast"` or `"vision"` and that slot has no provider/model configured, resolves `"chat"` transparently.
- `call(..., tier: ModelTier = "chat")` — allows small inline helpers to opt into `"fast"` or `"vision"` with one parameter.
- `status()` — keeps `{"chat": bool, "embedding": bool}` and adds `"fast": bool, "vision": bool` (reflecting effective availability including fallback, or explicit slot readiness — *our call: `fast` and `vision` report `True` when either their own slot or `chat` is configured, plus an optional `configured_tiers` detail on the settings API so the Settings UI knows which slots are explicitly overridden*).

**Admin Settings UI (`/ai/`):**
- Renders cards for **Chat (Default)**, **Fast (Optional — falls back to Chat)**, **Vision (Optional — falls back to Chat)**, **Embeddings**, **Agent Guardrails**, and **Network**.
- Each model slot card reuses `SlotCard.tsx` with **Test connection** and **Load models**.
- All strings live in both `modules/ai/sm_ai/locales/en.json` and `de.json`.

---

### 4.2 Agent Registry & Role-Gated Toolsets

Consuming modules register agents during startup (`on_startup`) via `sm_ai.contracts.register_agent(definition)` (stored on `app.state.sm_ai`, never in a process-global that leaks across test apps).

```python
@dataclass(frozen=True, slots=True)
class AgentDefinition(Generic[DepsT]):
    id: str                                   # e.g. "geowiki.assistant"
    title: str                                # Human-readable label
    agent: Agent[DepsT, Any]                  # Consumer's Pydantic AI Agent (instructions, toolsets, output)
    deps_factory: Callable[[AiRequestContext], Awaitable[DepsT] | DepsT]
    tier: ModelTier = "chat"                  # Default model tier (can be overridden per run if allowed)
    required_permissions: tuple[str, ...] = () # Permissions required to invoke this agent at all
    required_roles: tuple[str, ...] = ()      # Optional role gate (OR semantics if non-empty)
    authorize_scope: Callable[[AiRequestContext, str | None, str | None], Awaitable[bool]] | None = None
    attachment_resolver: Callable[[AiRequestContext, str], Awaitable[BinaryContent]] | None = None
    max_requests: int | None = None           # Optional per-agent override (clamped <= AiSettings cap)
    max_tokens: int | None = None             # Optional per-agent override (clamped <= AiSettings cap)
    allow_thread_sharing: bool = False        # Reserved hook for future cross-user visibility
```

`register_agent(app, definition)` is **web-app-only** (stored on `app.state.sm_ai`, never a process-global). Background Celery workers that never boot the FastAPI app pass their `AgentDefinition` (or Pydantic AI `Agent`) directly to `run_agent(...)`, avoiding any entry-point discovery boilerplate.

**`AiRequestContext` (passed to `deps_factory` and `authorize_scope`):**
Contains `tenant_id: str`, `user_id: str`, `roles: frozenset[str]`, `permissions: frozenset[str]`, `scope_type: str | None`, `scope_id: str | None`, `session: AsyncSession`, and `request_metadata: dict[str, Any]` (opaque UI context passed by the frontend, e.g. active viewport bbox, selected task ID — untrusted input that the consumer's `deps_factory` validates).

**Role- and permission-gated toolsets (`PermissionedToolset`):**
A lightweight `AbstractToolset` wrapper exported from `sm_ai.contracts`:
- Consuming modules tag tools with `permissions=("geowiki.review",)` or `roles=("reviewer",)` and/or `requires_approval=True` (via helper decorator or metadata map).
- On every run, `PermissionedToolset` filters visible tools against `AiRequestContext.permissions` / `roles` *before* sending tool schemas to the LLM, AND re-checks on execution (defense in depth).
- If a tool has `requires_approval=True`, it integrates with Pydantic AI's native `ApprovalRequired` / `DeferredToolRequests` mechanism.

---

### 4.3 Server-Side Thread Store

`simple_module_ai` ships a `ThreadStore` protocol in `sm_ai.contracts` plus a built-in SQLModel implementation backed by two tables (migrations live in `host/migrations/versions/` with `branch_labels = ("ai",)` on the initial revision):

#### Tables (both inherit `MultiTenantMixin`, guarded by `sm_ai/core/tenancy/_guard.py`)

1. **`ai_threads`**
   - `id: str` (ULID/UUID primary key)
   - `tenant_id: str` (indexed, from `MultiTenantMixin`)
   - `user_id: str` (indexed — owner)
   - `agent_id: str` (indexed — registered agent ID)
   - `scope_type: str | None` (indexed, e.g. `"campaign"`, `"task"`, `"location"`)
   - `scope_id: str | None` (indexed, e.g. `"42"`)
   - `title: str` (default `""`, editable or auto-derived from first user message)
   - `status: str` (`"idle" | "running" | "awaiting_approval"`)
   - `cancel_requested_at: datetime | None` (indexed/checked during streaming so cancellation works across multiple uvicorn workers or Kubernetes replicas without requiring Redis)
   - `pending_approval_json: dict | None` (JSON/JSONB — server-owned serialized `DeferredToolRequests` + `run_id` + expiry when `status == "awaiting_approval"`)
   - `total_input_tokens: int = 0`, `total_output_tokens: int = 0`, `total_requests: int = 0`
   - `created_at: datetime`, `updated_at: datetime`

2. **`ai_messages`**
   - `id: str` (ULID/UUID primary key)
   - `tenant_id: str` (from `MultiTenantMixin`)
   - `thread_id: str` (FK -> `ai_threads.id` ON DELETE CASCADE, indexed)
   - `seq: int` (monotonic per thread, unique on `(thread_id, seq)`)
   - `run_id: str` (groups messages belonging to one agent turn)
   - `payload_json: dict` (JSON/JSONB — serialized via Pydantic AI's `ModelMessagesTypeAdapter`, preserving text, tool calls, tool returns, and thinking parts; binary image bytes are **stripped before persistence** and replaced with lightweight metadata descriptors `{kind: "image_omitted", media_type, sha256, size_bytes, ref}` so DB rows never bloat with multi-MiB base64 and follow-up turns do not re-send stale image payloads unless re-attached or fetched via a tool)
   - `input_tokens: int = 0`, `output_tokens: int = 0`, `model_name: str = ""`
   - `created_at: datetime`

#### Security & Concurrency Invariants
- **Tenancy:** Every endpoint binds the tenant via `sm_ai.core.tenancy.bind_admin` (matching `events`/`newsletter` parity). An unbound query fails closed (`TenantUnbound`).
- **Ownership:** By default, a thread is accessible only to `(tenant_id, user_id)`. If `authorize_scope` is set on the `AgentDefinition`, it is also checked on thread creation and access (so a user who loses access to a GeoWiki campaign cannot continue chatting in that campaign's thread).
- **One active run per thread:** Starting a turn atomically transitions `status` from `"idle"` -> `"running"` (or `"awaiting_approval"` -> `"running"` on resume) using a row lock (`SELECT ... FOR UPDATE` on Postgres; atomic conditional update on SQLite). Concurrent turns on the same thread return `409 Conflict` (`thread_busy`).
- **Approval integrity:** When a run pauses for approval, `pending_approval_json` stores the exact `run_id`, `tool_call_id`s, tool names, and arguments. Resuming requires matching `run_id` and `tool_call_id`s from the server record; arbitrary client-supplied tool results are rejected (`400` / `409`).
- **Swappable store:** `ThreadStore` is a `Protocol` in `sm_ai.contracts`; hosts use the built-in SQLModel store by default, or can supply a custom implementation at startup if needed.

---

### 4.4 TanStack AI Streaming Protocol & HTTP Surface

#### Wire Protocol: TanStack AI (AG-UI SSE)
TanStack AI (`@tanstack/ai-react` `useChat` with `fetchServerSentEvents`) consumes standard Server-Sent Events (`text/event-stream`) using AG-UI `StreamChunk` payloads:
- `RUN_STARTED` (`threadId`, `runId`)
- `TEXT_MESSAGE_START` / `TEXT_MESSAGE_CONTENT` (`delta`) / `TEXT_MESSAGE_END`
- `TOOL_CALL_START` / `TOOL_CALL_ARGS` / `TOOL_CALL_END` / `TOOL_CALL_RESULT`
- `CUSTOM` — used for:
  - **Tool approval interrupts** (matching TanStack AI's `tool-approval` interrupt payload with `interruptId`, `toolCallId`, `toolName`, `args`, `runId`)
  - **Consumer domain events** (e.g., GeoWiki emitting a custom `"map.highlight"` or `"annotation.preview"` event from inside a tool via `ctx.deps` / an event emitter helper so the React client receives it in `onCustomEvent`)
- `RUN_FINISHED` (`runId`, `usage`, `finishReason`)
- `RUN_ERROR` (`code`, `message`)
- Periodic SSE keep-alive comments (`: ping\n\n` every 15s) during long-running GIS tool calls so reverse proxies don't drop the stream.

**Implementation choice (*our call*):** Implement a dedicated, zero-extra-dependency `TanStackEventEncoder` inside `sm_ai/streaming/` that maps Pydantic AI 2.53.0's native `AgentStreamEvent` (`PartStartEvent`, `PartDeltaEvent`, `FunctionToolCallEvent`, `FunctionToolResultEvent`, `DeferredToolRequests`) directly to TanStack AI's SSE `StreamChunk` JSON format. This avoids pulling in an immature third-party Python adapter package while keeping full control over server-side thread loading, approval interrupts, keep-alives, and custom events. (We will pin and test against the exact `@tanstack/ai` v1.x chunk schema.)

#### HTTP Endpoints (under `/api/ai/`, all authenticated + CSRF-protected on writes)
- `GET /api/ai/agents` — lists registered agents the current user is permitted to use (`id`, `title`, `tier`, `available`).
- `GET /api/ai/threads` — lists the current user's threads (filterable by `agent_id`, `scope_type`, `scope_id`, paginated).
- `POST /api/ai/threads` — creates a new thread (`agent_id`, optional `scope_type`, `scope_id`, `title`).
- `GET /api/ai/threads/{thread_id}` — returns thread metadata, UI-formatted message history, cumulative usage, and any pending approval interrupts.
- `DELETE /api/ai/threads/{thread_id}` — hard-deletes the thread and cascades `ai_messages` immediately (no soft-archive zombie rows).
- `POST /api/ai/threads/{thread_id}/messages` — streams a new user turn (`text/event-stream`). Accepts **either** `@tanstack/ai-react` `useChat`'s default `{ messages, threadId, runId, parentRunId, resume, data }` body (in which case all prior client-sent `messages` are **discarded** and only the final new user message or `resume` payload is extracted) **or** a minimal `{ content, attachments, request_metadata }` / `{ resume }` body. This keeps `useChat` + `fetchServerSentEvents` working out of the box on a single URL while preserving the server-owned history invariant.
- `POST /api/ai/threads/{thread_id}/cancel` — sets `cancel_requested_at` on `ai_threads` (cross-process / multi-replica safe, no Redis required) and also signals any local in-process `CancellationToken` fast-path on `app.state.sm_ai`.

#### Retention Cleanup
`sm_ai.contracts.purge_expired_threads(session, *, older_than_days: int | None = None)` hard-deletes idle threads whose `updated_at` exceeds `thread_retention_days` (no-op when `0`). `sm_ai` also ships an optional Celery beat task (`ai.purge_expired_threads`, matching `events`/`newsletter` conventions) that calls this contract per tenant when a host runs Celery beat, while remaining optional for hosts without workers.

#### Programmatic Runtime Helpers
For modules that want custom routes or background worker agents (not HTTP chat), `sm_ai.contracts` also exports:
- `run_agent(definition_or_agent, prompt, *, context, thread_id=None, tier=None, ...)` (workers pass their `AgentDefinition` / `Agent` directly; web callers may also look up by `agent_id` via `get_agent(app, agent_id)`)
- `stream_agent(...)` — yields TanStack AI SSE chunks for embedding in a custom FastAPI `StreamingResponse`.

---

### 4.5 Metering, Guardrails & Error Handling

- **Billing integration (`ai.requests`):**
  - New user turns charge 1 `ai.requests` quota unit in-handler before starting the model run (preserving billing's 402/409 envelopes and refunding on setup/provider error before any streamed output).
  - **HITL approval resumes (`resume` payloads) do not charge a second unit** — they continue the already-charged turn after the user approves or denies a paused tool call.
  - Multi-step tool loops within a single turn are bounded by `agent_max_requests` and `agent_max_tokens` (`UsageLimits`). Actual token/request counts are persisted on `ai_messages` and aggregated on `ai_threads` so future token-based billing or dashboards have exact data.
- **Multimodal inputs:**
  - User turns accept either inline image attachments (explicit MIME allowlist: `image/png`, `image/jpeg`, `image/webp`; configurable caps in `AiSettings`, default **4 MiB per image, max 4 images per turn** to stay safely under `max_request_body_bytes`) or **consumer file references** (`{ type: "ref", ref: "..." }`) resolved and authorized server-side via `AgentDefinition.attachment_resolver(ctx, ref)` (preventing SSRF/IDOR and letting GeoWiki pass satellite tile/location refs without base64 upload round-trips).
  - Raw image bytes are never persisted in `ai_messages.payload_json` (only lightweight metadata descriptors are saved).
- **Error normalization:**
  - Provider failures, quota errors, `UsageLimitExceeded`, and cancellations map to stable error codes (`ai_not_configured`, `quota_exceeded`, `usage_limit_exceeded`, `thread_busy`, `approval_invalid`, `cancelled`, `ai_error`) — never leaking raw provider stack traces or secrets to the browser.

---

## 5. Repo & Framework Constraints

- **Module layout:** Follows `docs/module-layout.md` (`models/`, `core/tenancy/`, `agents/`, `threads/`, `streaming/`, `connections/`, `metering/`, `contracts/`, `web/`, `ui/`, `pages/`, `locales/`).
- **300-line file cap:** Every `.py`, `.ts`, and `.tsx` file under `modules/ai/` stays under 300 lines.
- **Type checking:** `sm_ai/contracts/` and its callers stay clean under `basedpyright` (`sqlmodel.col()` for queries).
- **Migrations:** Added in `host/migrations/versions/` with `branch_labels = ("ai",)` on the first `ai` revision, verified with `alembic check` on both SQLite and Postgres, maintaining a single head.
- **Tenancy parity:** `sm_ai/core/tenancy/` follows the repo's fail-closed guard pattern (`scripts/tests/parity_tenancy.py`).
- **Secret rotation parity:** `fast_api_key` and `vision_api_key` added to `scripts/reencrypt_secrets.py` (`reencrypt_support.TARGETS`).
- **Python compatibility:** Runs on Python 3.12 and 3.14; no `==` framework pins in `modules/ai/pyproject.toml`.
- **i18n:** Every new Settings UI string added to both `en.json` and `de.json`.

---

## 6. Decisions Summary

### Decided by You
1. `simple_module_ai` stays a **thin, generic, extensible backend layer** on Pydantic AI; GeoWiki builds its own domain tools, prompts, and frontend chat UI on top.
2. **All foundational AI settings** live in `simple_module_ai`'s Admin Settings UI — no downstream AI settings UI.
3. **Built-in server-side Thread Store** (DB tables behind a `ThreadStore` protocol) rather than staying zero-table.
4. **TanStack AI** streaming protocol (`@tanstack/ai-react` `useChat` + `fetchServerSentEvents`) instead of Vercel AI SDK.

### Our Calls (Sensible Defaults — Easy to Override)
1. **Fixed semantic model tiers** (`chat`, `fast`, `vision`, `embeddings`) with automatic fallback of `fast`/`vision` -> `chat`, rather than arbitrary admin-named profiles.
2. **Zero-extra-dep `TanStackEventEncoder`** inside `sm_ai` translating Pydantic AI 2.53.0 events directly to TanStack AI's AG-UI SSE chunks (pinned to the exact `@tanstack/ai` / `@tanstack/ai-react` version during planning).
3. **Single-endpoint turn + resume with server-owned history:** `POST /api/ai/threads/{thread_id}/messages` accepts `useChat`'s default `{ messages, resume, ... }` payload (discarding prior client messages and reading only the new user message or `resume` decision) as well as a minimal `{ content, attachments }` payload.
4. **Private threads by default** (`(tenant_id, user_id)` ownership + optional `authorize_scope` hook on `AgentDefinition`), with **hard-delete** on `DELETE` and a `purge_expired_threads()` contract + optional Celery beat task for `thread_retention_days`.
5. **Billing & HITL resumes:** 1 `ai.requests` unit per new user turn (in-handler, so approval resumes don't double-charge), bounded by `UsageLimits` (`agent_max_requests`, `agent_max_tokens`) with exact token accounting stored on threads/messages.
6. **Multimodal attachments:** Consumer-provided `attachment_resolver(ctx, ref)` hook for domain imagery refs (zero base64 upload round-trips, server-side auth), plus inline image uploads (default 4 MiB / 4 images per turn); raw binary bytes are stripped before persisting `ai_messages.payload_json` (lightweight metadata descriptors stored instead).
7. **Cross-replica cancellation without Redis:** DB `cancel_requested_at` column checked during streaming + local in-process `CancellationToken` fast-path.
8. **Web-only registry, direct worker invocation:** `register_agent(app, definition)` stays on `app.state.sm_ai`; Celery workers pass their `AgentDefinition` / `Agent` directly to `run_agent(...)`.

---

## 7. Left to the Builder

- Exact module file decomposition within the 300-line cap.
- Internal helper names and Pydantic DTO structures for the HTTP endpoints.
- Exact Alembic revision ID and index names (following `host/migrations/README.md`).
- Unit, Postgres, and Playwright test structure (using Pydantic AI's `TestModel` / `FunctionModel` for deterministic agent, tool-approval, and streaming tests).
