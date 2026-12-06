# simple_module_ai

AI base module for [SimpleModule](https://docs.py.simplemodule.dev) apps: a
provider-configurable service layer (`chat`, `fast`, `vision`, and `embeddings`
slots) with DB-backed settings, encrypted keys, an admin page, and a shared
Pydantic AI agent platform (registry, permissioned toolsets, multi-tenant thread
store, HITL tool approvals, and TanStack AI / AG-UI SSE streaming).

The module owns **connection configuration** and the **shared agent runtime**.
Consuming modules own domain **behaviour** — agent instructions, domain tools,
and UI integration.

**Full documentation** lives in [`docs/`](docs/index.md):
[user guide](docs/user-guide.md) (the AI settings page),
[agents](docs/agents.md) (registering agents, toolsets, threads, and streaming),
[API reference](docs/api-reference.md) (the `sm_ai.contracts` API and the HTTP
routes), [operations](docs/operations.md) (install, settings, key rotation,
troubleshooting) and
[architecture](docs/architecture.md).

## Install

```bash
pip install simple_module_ai
```

Add `simple_module_ai` to your host's dependencies; it is discovered at boot
via the `simple_module` entry point. Run an Alembic migration (`alembic upgrade
head`) to create its two multi-tenant thread tables (`ai_threads` and
`ai_messages`).

## Usage (consuming from another module)

Declare the dependency in your module's `ModuleMeta`:

```python
meta = ModuleMeta(name="MyModule", depends_on=["Ai"], ...)
```

Then resolve connections wherever you need them:

```python
from pydantic_ai import Agent
from sm_ai.contracts import AiNotConfiguredError, resolve_model, resolve_embedder

agent = Agent(instructions="...", output_type=MySchema)
result = await agent.run(text, model=resolve_model())

embedder = resolve_embedder()  # raises AiNotConfiguredError until the
result = await embedder.embed_documents(chunks)  # embedding slot is set up
```

`resolve_model(model_name=...)` overrides the configured model name for
same-endpoint multi-model setups. `embedding_dim()` returns the configured
vector width. All errors subclass `AiError`.

> The import package is `sm_ai`, not `ai` — the bare name belongs to another
> PyPI project and would collide in hosts that install it.

## Usage metering

With the `billing` module installed, every AI request a consumer serves can
count against the organisation's plan as the `ai.requests` meter, a counter
that resets each billing period. Without billing nothing is metered or
limited, and nothing is imported: ai has no dependency on billing.

On startup the module registers `ai.requests` with billing's meter registry,
so the plan editor suggests it (absent is unlimited, `0` forbids). The
module serves no chat of its own, so the consumer guards the route that
calls the model:

```python
from sm_ai.contracts import RequiresAiRequest, resolve_model

@router.post("/summarise", dependencies=[RequiresAiRequest()])
async def summarise(...):
    result = await agent.run(text, model=resolve_model())
```

It is billing's `RequiresQuota("ai.requests")`: past the limit the route
answers 402 `quota_exceeded`, and the charge is refunded only when the
handler **raises**, so let a provider error propagate rather than return an
error response. A streaming response is charged when the handler returns it;
a failure mid-stream refunds nothing. `utils/quotaError.ts` turns the 402
into a translated message, and this module's API client uses it. See
[the API reference](docs/api-reference.md#usage-metering-requiresairequest).

## Settings

Four slots — `chat`, `fast`, `vision`, and `embeddings` — each with provider
(`anthropic`, `openai`, `google`, `openai_compatible`; `embeddings` excludes
`anthropic`), model, base URL and API key, plus platform-wide agent guardrails
(max requests, max tokens, timeout, thread retention days, attachment limits).
Unconfigured `fast` and `vision` tiers transparently fall back to `chat`. The
`openai_compatible` provider covers vLLM, Ollama and LM Studio (base URL
required; a blank key is replaced by a protocol-satisfying placeholder).

Configure at `/admin/ai/` (permission `ai.manage`) or headlessly with
`scripts/set_setting.py sm_ai <field> <value>`. The generic Settings screen
links to `/admin/ai/` rather than editing these fields itself, so the page's
validation and key encryption apply to every save. The module
reads no `SM_AI_*` environment variables: settings live in the database at
SYSTEM scope, so every tenant shares one provider configuration and one API
key per slot. API keys are encrypted at
rest with a key derived from `SM_SECRET_KEY`. Rotating that secret keeps them
readable while the old key is in `SM_SECRET_KEY_PREVIOUS`
(`docs/secret-key-rotation.md`); without it they surface as unreadable and
must be re-entered. A
settings save hot-reloads the worker that handled it; other workers pick
the change up on restart. Celery workers and scripts that never run the web
host read the same settings themselves, re-reading at most once a minute.

## Routes

| Route | Purpose |
|---|---|
| `GET /admin/ai/` | admin settings page (System → AI) |
| `/ai` and `/ai/...` | permanent 308 redirect to `/admin/ai` and `/admin/ai/...`, preserving path and query |
| `GET`/`PUT /api/ai/settings` | read (secrets masked) / update |
| `POST /api/ai/test` | probe the chat, fast, vision, or embedding slot |
| `POST /api/ai/models` | list the model ids the slot's saved endpoint serves (first 500, sorted) |
| `GET /api/ai/agents` | list registered agents permitted for the current user |
| `GET`/`POST /api/ai/threads` | list or create server-owned conversation threads |
| `GET`/`DELETE /api/ai/threads/{thread_id}` | read thread history & pending approvals / delete thread |
| `POST /api/ai/threads/{thread_id}/messages` | run a turn or resume HITL approval (TanStack AI SSE stream) |
| `POST /api/ai/threads/{thread_id}/cancel` | request cooperative cancellation of an active run |

Writes require the framework's `X-CSRF-Token` header bound to the session (the
admin page sends it automatically; it is the framework's `csrfToken` shared prop).

The package follows the [module layout](../../docs/module-layout.md); see its
[code map](docs/code-layout.md) for the feature areas and test folders.
