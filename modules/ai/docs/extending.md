# Extending `simple_module_ai` — Extension Points & Best Practices

This guide documents **every extension point** `simple_module_ai` exposes to consuming
SimpleModules, along with production best practices and security invariants.

Every pattern below is implemented end-to-end in the runnable sample module
[`examples/geowiki_demo/`](../../../examples/geowiki_demo/README.md), which mounts at
`/geowiki-demo/` in the demo host.

---

## Extension map

| # | Extension point | Contract import (`sm_ai.contracts`) | Where it lives in `examples/geowiki_demo` |
|---|---|---|---|
| 1 | Module dependency & startup registration | `AgentDefinition`, `register_agent` | `geowiki_demo/module.py`, `agents/assistant.py` |
| 2 | Model tier routing (`chat` / `fast` / `vision`) | `resolve_model(tier=...)`, `AgentDefinition.tier` | `agents/assistant.py`, `agents/helpers.py` |
| 3 | Per-request dependencies & client metadata | `AiRequestContext`, `AgentDefinition.deps_factory` | `agents/deps.py` |
| 4 | Dynamic per-turn system instructions | Pydantic AI `@agent.instructions` + `RunContext` | `agents/assistant.py` |
| 5 | Scope authorization (`scope_type`, `scope_id`) | `AgentDefinition.authorize_scope` | `agents/deps.py` |
| 6 | Permission- & role-gated toolsets | `PermissionedToolset`, `ToolPolicy` | `agents/tools.py` |
| 7 | Human-in-the-loop (HITL) approvals | `ToolPolicy(requires_approval=True)`, `ApprovalDecision` | `agents/tools.py`, `ui/components/ChatPanel.tsx` |
| 8 | Live custom AG-UI SSE events | `CustomEventEmitter` (`ctx.custom_events.emit`) | `agents/tools.py`, `ui/components/ChatPanel.tsx` |
| 9 | Server-side attachment references | `AgentDefinition.attachment_resolver`, `AttachmentInput` | `agents/deps.py`, `ui/components/ChatPanel.tsx` |
| 10 | Single-call structured output (`fast` / `vision`) | `call(..., tier=..., output_type=...)`, `RequiresAiRequest` | `agents/helpers.py`, `web/api.py` |
| 11 | Embeddings & vector dimension | `resolve_embedder()`, `embedding_dim()` | `agents/helpers.py`, `web/api.py` |
| 12 | Headless / Celery worker agent execution | `run_agent(...)`, `stream_agent(...)`, `consume_requests(...)` | `tests/test_geowiki_demo.py` |
| 13 | Slot availability & graceful degradation | `status()`, Inertia `ai` shared prop | `web/views.py`, `pages/Workspace.tsx` |
| 14 | Per-agent guardrails & thread lifecycle | `max_requests`, `max_tokens`, `/api/ai/threads` | `agents/assistant.py`, `ui/utils/api.ts` |

---

## 1. Declare the dependency and register agents in `on_startup`

Declare `depends_on=["Ai"]` on your `ModuleMeta` and register your `AgentDefinition` inside
`on_startup(app)`. Always import exclusively from `sm_ai.contracts` (enforced by
`scripts/check_sibling_contracts.py`).

```python
from fastapi import FastAPI
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from sm_ai.contracts import AgentDefinition, register_agent

class GeoWikiDemoModule(ModuleBase):
    meta = ModuleMeta(
        name="GeoWikiDemo",
        route_prefix="/api/geowiki-demo",
        view_prefix="/geowiki-demo",
        depends_on=["Ai"],
        version="0.0.17",
        i18n_audience="admin",
        requires_framework=">=1.0,<2.0",
    )

    async def on_startup(self, app: FastAPI) -> None:
        register_agent(app, build_agent_definition(app))
```

**Best practices:**
- Never store agents or domain state in module-level process globals. `register_agent(app, ...)`
  stores definitions on `app.state.sm_ai` so multiple test apps stay isolated.
- Namespace agent IDs as `<module>.<name>` (e.g. `geowiki_demo.assistant`).

---

## 2. Choose the right model tier (`chat`, `fast`, `vision`, `embeddings`)

`simple_module_ai` exposes four admin-configured slots in `/ai/`:

- **`chat`** — primary conversational & tool-calling model (`AgentDefinition(tier="chat")`).
- **`fast`** — low-latency / lower-cost model for autocomplete, tagging, quick classification.
- **`vision`** — multimodal model for image/patch inspection.
- **`embeddings`** — vector model (`resolve_embedder()`, `embedding_dim()`).

**Fallback rule:** If an administrator leaves `fast` or `vision` unconfigured, `resolve_model(tier=...)`
and `call(..., tier=...)` transparently fall back to `chat`. Your module does not need fallback boilerplate.

---

## 3. Bind per-request dependencies and `request_metadata` (`deps_factory`)

`deps_factory(ctx: AiRequestContext)` runs on every turn (including HITL resumes) and builds
the typed `deps` object injected into every Pydantic AI tool via `RunContext[MyDeps]`.

```python
@dataclass(slots=True)
class GeoWikiDeps:
    ai_context: AiRequestContext
    store: GeoWikiStore
    campaign_id: str
    active_parcel_id: str | None = None
    viewport: dict[str, Any] | None = None

async def build_deps(ctx: AiRequestContext) -> GeoWikiDeps:
    meta = ctx.request_metadata or {}
    raw_parcel = meta.get("active_parcel_id")
    active_parcel_id = str(raw_parcel).strip() if isinstance(raw_parcel, str) and raw_parcel else None
    return GeoWikiDeps(
        ai_context=ctx,
        store=get_store(app),
        campaign_id=ctx.scope_id or "evotrain-2026",
        active_parcel_id=active_parcel_id,
    )
```

**Best practices:**
- **Store `ai_context=ctx` on your deps object** so `PermissionedToolset` can resolve it dynamically
  via `context=lambda run_ctx: run_ctx.deps.ai_context`.
- **Treat `request_metadata` as untrusted UI hints** (selected item ID, map bounds). Always validate
  types and never trust it for authorization — use `ctx.user_id`, `ctx.tenant_id`, `ctx.roles`,
  `ctx.permissions`, and `authorize_scope` for access control.

---

## 4. Dynamic per-turn instructions

Use a single `@agent.instructions` function to combine your static domain prompt with per-turn
context (selected parcel, campaign ID, locale) from `RunContext[MyDeps]`:

```python
@agent.instructions
def active_parcel_context(ctx: RunContext[GeoWikiDeps]) -> str:
    parts = [_SYSTEM_INSTRUCTIONS, f"Active campaign: {ctx.deps.campaign_id}."]
    if ctx.deps.active_parcel_id:
        parts.append(f"The user currently has parcel {ctx.deps.active_parcel_id} selected.")
    return "\n\n".join(parts)
```

> **vLLM / OpenAI-compatible best practice:** Avoid combining both `Agent(instructions=...)` and
> `@agent.instructions` — strict Jinja chat templates (e.g. Qwen3 on vLLM) reject requests with
> multiple system messages (`"System message must be at the beginning"`). Returning one combined
> string from `@agent.instructions` works identically across OpenAI, Anthropic, Gemini, and vLLM.

---

## 5. Enforce domain scope authorization (`authorize_scope`)

Threads can be scoped to a domain resource (`scope_type="campaign"`, `scope_id="evotrain-2026"`).
Provide `authorize_scope(ctx, scope_type, scope_id) -> bool` on `AgentDefinition`.

```python
async def authorize_campaign_scope(
    ctx: AiRequestContext,
    scope_type: str | None,
    scope_id: str | None,
) -> bool:
    if scope_type is None and scope_id is None:
        return True
    if scope_type != "campaign":
        return False
    return bool(scope_id and await user_can_access_campaign(ctx.session, ctx.user_id, scope_id))
```

**Security invariant:** `simple_module_ai` calls `authorize_scope` on thread creation, thread read,
and **every** turn and HITL resume — if a user loses campaign access mid-conversation, subsequent
reads and resumes fail immediately with `403`.

---

## 6. Gate tools by permission & role (`PermissionedToolset`)

Wrap any Pydantic AI `FunctionToolset` (or `AbstractToolset`) in `PermissionedToolset`:

```python
gated = PermissionedToolset(
    wrapped=tools,
    policies={
        "list_campaign_parcels": ToolPolicy(permissions=("geowiki_demo.label",)),
        "submit_annotation": ToolPolicy(
            permissions=("geowiki_demo.label",),
            requires_approval=True,
            approval_metadata={"action": "submit_annotation", "risk": "medium"},
        ),
        "accept_annotation": ToolPolicy(
            permissions=("geowiki_demo.review",),
            requires_approval=True,
            approval_metadata={"action": "accept_annotation", "risk": "high"},
        ),
    },
    context=lambda run_ctx: run_ctx.deps.ai_context,
)
```

**Why this matters:**
- Unauthorized tools are **filtered out of the schema sent to the LLM** (reducing prompt surface and
  preventing hallucinated unauthorized calls) AND re-checked at execution time (`ToolPermissionError`).
- `permissions` uses **AND** semantics; `roles` uses **OR** semantics when non-empty.
- Set `default_policy=ToolPolicy(permissions=("my_module.admin",))` when you want new tools to be
  fail-closed unless explicitly listed.

---

## 7. Human-in-the-loop (HITL) approvals

Set `requires_approval=True` on any state-mutating or high-impact `ToolPolicy`.

1. When the LLM invokes the tool, `PermissionedToolset` raises Pydantic AI's `ApprovalRequired`.
2. `simple_module_ai` pauses the run, saves `pending_approval` server-side on `ai_threads` (status
   `awaiting_approval`), and emits a `CUSTOM` chunk (`name: "tool-approval"`) followed by
   `RUN_FINISHED` (`finishReason: "tool_approval"`).
3. Your UI displays an **Approve / Deny** card and posts:
   ```json
   {
     "resume": {
       "runId": "<from tool-approval>",
       "toolCallId": "<from tool-approval>",
       "approved": true
     }
   }
   ```
   to `POST /api/ai/threads/{thread_id}/messages`.
4. **Billing & security:** A verified HITL resume charges **0** additional `ai.requests` units.
   Forged or mismatched `runId`/`toolCallId` payloads are rejected with `409 approval_invalid`.

---

## 8. Emit real-time custom UI events (`CustomEventEmitter`)

Tools can drive live UI side effects (highlighting a parcel on a map, drawing a proposed polygon,
updating a table row) during streaming without waiting for the final text response:

```python
emitter = ctx.deps.ai_context.custom_events
if emitter is not None:
    await emitter.emit("map.highlight", {"parcelId": parcel.id, "lat": parcel.lat, "lon": parcel.lon})
```

The SSE stream interleaves these immediately as AG-UI `CUSTOM` frames:

```json
{"type": "CUSTOM", "name": "map.highlight", "value": {"parcelId": "P-42", "lat": 48.0674, "lon": 16.3571}}
```

---

## 9. Server-side attachment references (`attachment_resolver`)

Never trust client-supplied URLs or file paths. Instead, let the frontend send an opaque domain
reference such as `{"type": "ref", "ref": "parcel:P-42/sentinel2"}` and resolve + authorize it
server-side in `AgentDefinition.attachment_resolver`:

```python
async def resolve_parcel_attachment(ctx: AiRequestContext, ref: str) -> BinaryContent:
    parcel_id = parse_parcel_ref(ref)  # raises ValueError on invalid format
    parcel = await load_authorized_parcel(ctx, parcel_id)
    return BinaryContent(data=render_sentinel2_png(parcel), media_type="image/png")
```

**Privacy & storage:** `simple_module_ai` enforces `max_attachment_bytes` and
`max_attachments_per_turn`, sends the resolved `BinaryContent` to the model for that turn only, and
strips binary bytes before saving to `ai_messages` (storing `{kind: "image_omitted", sha256, ...}`).

---

## 10. Single-call structured helpers (`call` + `RequiresAiRequest`)

For non-conversational AI actions (one-click classification, summarization, patch inspection), use
`sm_ai.contracts.call(...)` instead of a full thread:

```python
@router.post("/parcels/{parcel_id}/quick-classify")
async def quick_classify(
    parcel_id: str,
    charge: Any = RequiresAiRequest(),
) -> dict[str, Any]:
    result = await call(
        f"Classify parcel {parcel_id} ...",
        QuickClassification,
        tier="fast",
        request_charge=charge,
    )
    return {"model": result.model_name, "classification": result.output.model_dump()}
```

For vision tasks, pass `images=[BinaryContent(data=png_bytes, media_type="image/png")]` and
`tier="vision"`. See [single-call.md](single-call.md) for worker metering (`tenant_id`,
`idempotency_key`, `source`) and `AiCallError.code` handling.

---

## 11. Embeddings (`resolve_embedder` & `embedding_dim`)

```python
from sm_ai.contracts import embedding_dim, resolve_embedder

embedder = resolve_embedder()
dim = embedding_dim()  # raises AiNotConfiguredError if unset
result = await embedder.embed_documents([text])
```

Always check `embedding_dim()` when creating or migrating vector columns/indexes so your store
matches the administrator's configured embedding model.

---

## 12. Headless & Celery worker execution (`run_agent` / `stream_agent`)

Background workers that never boot FastAPI call `run_agent(definition, prompt, context=..., ...)`
directly and meter via `await consume_requests(tenant_id, idempotency_key=..., source=...)`.
In tests, pass `model=FunctionModel(...)` or `model=TestModel()` to `run_agent` / `stream_agent`
for fast, deterministic coverage without network calls.

---

## 13. Graceful degradation (`status()` & shared props)

- Server-side: call `sm_ai.contracts.status()` to check `{"chat": bool, "fast": bool, "vision": bool, "embedding": bool}` before rendering AI controls or scheduling background jobs.
- Client-side: check the `ai` shared prop or pass slot booleans from your Inertia view so buttons
  link administrators to `/ai/` when no provider is configured yet.

---

## 14. Guardrails, CSRF, and cancellation best practices

- **Clamp guardrails per agent:** `AgentDefinition(max_requests=10, max_tokens=16_000)` is always
  clamped against the admin's global limits in `/ai/` — an agent can only tighten, never loosen,
  global budgets.
- **Protect every mutating endpoint with `RequiresCsrf()`** and pass `X-CSRF-Token` from Inertia's
  `csrfToken` shared prop on all `POST` / `DELETE` calls (including `/api/ai/threads/...`).
- **Wire Cancel:** Expose a Cancel button during streaming that calls
  `POST /api/ai/threads/{thread_id}/cancel` (safe across multiple uvicorn replicas via DB flag +
  local `CancellationToken`).
- **Keep files modular & i18n-complete:** Use named constants, keep files under 300 lines, set
  `i18n_audience="admin"` for console-only modules, and keep `locales/en.json` and `locales/de.json`
  in parity.
