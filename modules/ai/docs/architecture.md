# AI architecture

Design record: `docs/superpowers/specs/2026-08-19-ai-module-design.md`
(repo root). This page describes the code as it is.

## Boundary

**The module owns connections and the shared agent runtime; consumers own domain
behaviour.** `simple_module_ai` resolves provider, endpoint, key, and model name
across four slots (`chat`, `fast`, `vision`, `embedding`), and supplies the
app-scoped `AgentRegistry`, `PermissionedToolset`, server-side `ThreadStore`
(`ai_threads` / `ai_messages`), HITL tool-approval lifecycle, guardrails, and
TanStack AI / AG-UI SSE streaming. Consuming modules own their `Agent`
instructions, domain tools, model parameters (such as temperature), and UI
integration. The `model_name` argument to `resolve_model` remains an escape
hatch for serving several models from one endpoint.

## Storage: settings store + thread tables

`AiSettings` (`core/settings.py`) is registered with the framework settings
module's `register_module_settings` (`module.py`, `register_settings`). That
provides:

- per-field storage at SYSTEM scope under package `sm_ai`;
- hydration at lifespan start: `AiSettings(**db_overrides)`. `AiSettings`
  is a `DbBackedSettings`, which drops pydantic-settings' env, `.env` and
  secrets sources, as pagebuilder, news and billing do, so a field with no
  row is its default. Nothing is read while booting, so no field needs a
  restart;
- hot reload on save through `settings.module_settings.reload.apply_changes_and_reload`,
  which validates, writes the changed fields, swaps `.settings` and publishes
  `SettingsReloaded`.

For conversational agents, `models/thread.py` defines two multi-tenant SQLModel
tables — `ai_threads` and `ai_messages` — created through the host's Alembic
migrations and guarded by the fail-closed ORM tenancy hook in `core/tenancy/`.
Usage telemetry lives in `models/usage.py` (`ai_usage_events`), also guarded by
the tenancy hook: `usage/logger.py` writes one row best-effort (never storing
prompt or reply text) from both `sm_ai.contracts.call()` and the agent runtime,
`usage/queries.py` aggregates totals and breakdowns for `GET /api/ai/usage`, and
`usage/retention.py` purges expired rows alongside idle threads according to
`AiSettings.usage_retention_days` (default 90; `0` keeps indefinitely).

## From the store to a consumer's call

```
register_module_settings(app, "sm_ai", AiSettings, factory)
        │  factory = services.install(AiServices(settings=s))
        ▼
AiServices instance ──► app.state.sm_ai        (hydration / reload assign .settings)
        └────────────► services._current        (module-global holder)
                                │
sm_ai.contracts.resolve_model() ─► services.current_settings()
                                ─► resolve.build_chat_model(settings, model_name)
```

The factory stores **the same instance** in `app.state.sm_ai` and in the
module-global holder. Hydration and hot reload assign `.settings` on that
object, so `sm_ai.contracts` always sees the current values. Consumers never
touch `app.state` or pass a session.

A process that never registered the module — a Celery worker, a script — has
an empty holder. There `current_settings()` hydrates lazily through
`worker_settings.py` (#100): the framework's `hydrate_settings` over a
`SettingsStore` on a short-lived engine for `SM_DATABASE_URL`, so the
result is the web lifespan's (the DB row, else the default). It also installs
a secret provider resolving the secret the web app encrypts under: explicit
`SM_SECRET_KEY` (env, or the `.env` `BootstrapSettings` finds), else the
stored `host.secret_key`.
Framework 0.0.36's `SettingsReloaded` only travels the web process's in-memory
bus, so the worker caches for `LAZY_SETTINGS_TTL_SECONDS` (60 s) and
`services.invalidate()` forces a re-read. An unreachable or unmigrated
database falls back to the defaults with a warning, as the lifespan's
hydrate step does.

`resolve.py` is pure construction with no I/O, and nothing is cached. A new
model or embedder is built on every call: construction is cheap,
pydantic-ai's shared HTTP client keeps pooling connections, and a save applies
on the very next call. All validation goes through one function,
`_slot_inputs`, for both slots (rules in
[api-reference.md](api-reference.md#validation-both-resolve-functions)).
Provider membership is checked at resolve time, not save time, so an admin
can save a half-configured slot. The update DTO does validate provider names
and forbids a blank chat model.

The module calls a provider itself in two places only, both admin buttons in
`endpoints/api.py`. `POST /api/ai/test` takes one settings snapshot, so the
reported model always matches the configuration being tested. `POST
/api/ai/models` lists the saved endpoint's models through the provider SDK
(`discovery.py`, which reuses `resolve.slot_inputs` without the model-name
requirement). Both turn every exception into `ok: false` and log a
configuration or provider failure as one line, anything else with its
traceback.

## Keys

`crypto.py`: `Fernet(urlsafe_b64encode(HKDF-SHA256(secret, info="sm_ai:settings")))`,
stored as `enc:v2:<token>`; the 0.0.15 `enc:v1:` (`sha256(secret)`) is still
read until 0.1.0. Both open under `SM_SECRET_KEY` and every key in
`SM_SECRET_KEY_PREVIOUS` (a `MultiFernet`). The prefix makes the state
unambiguous: it decrypts (the key), it fails or names an unknown version
(`AiKeyUnreadableError`, never a fallback), or it is absent (plaintext, warned
once per field). The file is one of four copies (billing, newsletter, records)
pinned by the "stored-secret crypto" parity family. Only `AiService.build_changes`
(`service.py`) encrypts, and it trims the value first. Blank means keep the
stored key, and `clear_*` empties it.

The secret comes from a provider installed in `register_settings` that reads
the live app's `settings.secret_key` through a weakref. Test suites build many
apps, and a strong reference would keep the discarded ones alive. If the
provider has nothing, the module reads `SM_SECRET_KEY` from the process
environment, then from the project `.env` exactly as the framework's
`BootstrapSettings` finds it — `$SM_PROJECT_ROOT/.env`, else a bounded walk up
from the cwd to the project root — so it is the file the host itself reads,
never one that merely happens to sit in the working directory (cached, since
the file can't change without a restart). The placeholder default
`BootstrapSettings` carries never counts. The provider is consulted on every call and the derived `Fernet` is
cached per secret, so a call made before the app's secret exists can't fix the
fallback secret for the rest of the process.

`billing` uses the same scheme in its own `crypto.py` copy. A published module
must not import a sibling optional module.

## CSRF

The write API can change `chat_base_url` and so send the stored key to
another server. A forged cross-site `PUT` is therefore the threat.
The defence is the framework's, `simple_module_hosting.csrf`, the same one
billing, news, records and pagebuilder use:

- the API router carries `RequiresCsrf()`, which checks `X-CSRF-Token` against
  the session's token on `POST`/`PUT`/`PATCH`/`DELETE` and skips the check when
  no session is mounted;
- the framework shares the token as the `csrfToken` Inertia prop on every
  signed-in page (since 0.0.38; the module shares none of its own, #342);
- `utils/csrf.ts` reads it through `@simple-module-py/ui`'s `currentCsrfToken`
  (the server-rendered page, then every Inertia visit) and `utils/api.ts` sends
  it on every write.

There is no middleware and no cookie.

## Consuming from another module

Declare the dependency so the AI module registers first, and add
`simple_module_ai` (a range, never `==`) to your module's `pyproject.toml`:

```python
# my_module/module.py
meta = ModuleMeta(name="Summaries", depends_on=["Ai"], ...)
```

Resolve at call time, never at import or startup. Settings hydrate at lifespan
start and can change on any save:

```python
import logging

from pydantic import BaseModel
from pydantic_ai import Agent
from sm_ai.contracts import AiNotConfiguredError, resolve_embedder, resolve_model

logger = logging.getLogger(__name__)


class Summary(BaseModel):
    title: str
    bullets: list[str]


# Behaviour lives here: instructions, output type, model settings, retries.
summariser = Agent(
    instructions="Summarise the article in three bullets.",
    output_type=Summary,
    model_settings={"temperature": 0.2},
    retries=2,
)


async def summarise(text: str) -> Summary | None:
    try:
        result = await summariser.run(text, model=resolve_model())
    except AiNotConfiguredError as exc:
        logger.info("AI not set up (%s); skipping summary", exc.field)
        return None
    return result.output


async def index(chunks: list[str]) -> None:
    embedder = resolve_embedder()  # AiNotConfiguredError until the slot is set
    result = await embedder.embed_documents(chunks)
    ...  # store vectors; width = embedding_dim()
```

- Catch `AiNotConfiguredError` where "AI is off" is a valid state, and let
  `AiKeyUnreadableError` (or `AiError`) reach the admin as an error.
- Provider errors (auth, network, rate limits) come from Pydantic AI during
  `run()` / `embed_*()`, not from `resolve_*`.
- Create vector collections with `embedding_dim()`. When it changes, the
  consumer is responsible for re-indexing.
- In tests, pass a Pydantic AI `TestModel` to `run(model=...)` instead of
  calling `resolve_model()`.

## File map

| File | Responsibility |
|---|---|
| `module.py` | framework hooks: settings registration, secret provider, tenancy guard, permission, menu, routes |
| `core/settings.py` | `AiSettings`: model tiers (`chat`, `fast`, `vision`, `embedding`), guardrails, network policy |
| `core/services.py` | `AiServices` (`settings`, `agent_registry`, `thread_store`, `active_cancellations`) and global holder |
| `core/tenancy/` | fail-closed ORM tenancy guard and request binding (`bind_admin`, `tenant_scope`) |
| `core/worker_settings.py` | lazy, TTL-cached hydration where no host registered the module (workers) |
| `connections/resolve.py` | slot/tier validation (`fast`/`vision` fallback to `chat`) and model / embedder construction |
| `core/crypto.py` | `enc:v2:` Fernet layer (reads `enc:v1:`), key rotation |
| `models/thread.py` | `AiThread` and `AiMessage` multi-tenant SQLModel tables |
| `models/usage.py` | `AiUsageEvent` multi-tenant usage telemetry table (`ai_usage_events`, never stores prompts/replies) |
| `threads/` | `ThreadStore` protocol, `SqlModelThreadStore`, image-stripping serialization, retention purge |
| `usage/` | Best-effort usage logger (`record_usage`), summary queries (`query_usage_summary`), retention purge |
| `agents/` | `AgentRegistry`, `PermissionedToolset`, multimodal attachment resolver, `run_agent`/`stream_agent` |
| `streaming/` | `TanStackEventEncoder` (AG-UI SSE) and `useChat`/minimal payload parser |
| `metering/` | `requests.py` (`RequiresAiRequest`, `consume_requests`) and `turns.py` (in-handler turn metering) |
| `contracts/` | the public surface (`__init__.py`), errors, status, `call()`, API DTOs |
| `web/endpoints/` | `api.py` (settings, test, models), `usage.py` (`GET /api/ai/usage`), `agents.py`, `threads.py`, `views.py` (`Ai/Settings`) |
| `pages/Settings.tsx`, `ui/components/` | Admin Settings & Usage UI (`SlotCard.tsx`, `GuardrailsCard.tsx`, `UsageTab.tsx`, `quotaError.ts`) |
| `locales/en.json`, `locales/de.json` | console strings, namespace `ai` |
