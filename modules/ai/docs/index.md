# AI documentation

`simple_module_ai` gives every module in a SimpleModule app one shared place to
configure its AI providers and run conversational agents. An administrator sets
up up to four **slots** — **chat** (primary text generation), optional **fast**
and **vision** tiers (which fall back to **chat** when unset), and
**embeddings** (vectors) — by choosing a provider, a model, an optional base URL
and an API key. Other modules ask the AI module for a ready Pydantic AI model or
embedder, or register conversational agents on the built-in thread store and
TanStack AI / AG-UI SSE streaming runtime, and never handle keys or endpoints
themselves.

The module resolves *connections* and provides the shared *agent runtime*
(registry, permissioned toolsets, server-side threads, HITL approvals, SSE
streaming, and guardrails). Consuming modules own domain *behaviour*: agent
instructions, domain tools, and UI integration. For a single metered request,
use [slot status and one metered call](single-call.md).

Start with the document that matches what you are trying to do.

## Who should read what

| You are | Read |
|---|---|
| An administrator connecting the app to a provider | [user-guide.md](user-guide.md) |
| A developer building agents, toolsets, threads, or TanStack AI chat UIs | [agents.md](agents.md) |
| A developer extending `simple_module_ai` (all 14 extension points + best practices) | [extending.md](extending.md) |
| A developer calling the settings/agents/threads API, or using AI from another module | [api-reference.md](api-reference.md) |
| An operator installing it, configuring it headlessly, or answering "why does the AI say it isn't configured?" | [operations.md](operations.md) |
| A developer changing the module or building a module on top of it | [architecture.md](architecture.md) |

### [user-guide.md](user-guide.md) — for administrators

The **AI** settings page, using the exact UI labels: what each field in the
**Chat**, **Fast**, **Vision**, **Embeddings**, and **Agent guardrails** cards
means, how a stored API key is kept, replaced or cleared, and how **Test
connection** reports success and failure.

### [api-reference.md](api-reference.md) — for integrators

The Python contract other modules import (`resolve_model`,
`resolve_embedder`, `embedding_dim` and the errors), then the three HTTP routes
under `/api/ai`: permission, CSRF, request and response shapes, and what each
failure looks like.

### [operations.md](operations.md) — for operators

Installing the module, every setting and its default, configuring it without
the UI, that every tenant shares one configuration, how keys are
encrypted, what rotating `SM_SECRET_KEY` does, multi-worker behaviour, and a
troubleshooting table that starts from the symptom.

### [architecture.md](architecture.md) — for maintainers

How settings live in the shared settings store while conversation threads live
in `ai_threads` and `ai_messages`, how settings travel from the store to a
consumer's call, the validation rules each slot passes through, the crypto
format, the CSRF channel, and a worked example of consuming the module from
another module.

## The module in one paragraph

The AI module stores its configuration in the framework's shared settings store
and persists conversational threads and messages in two multi-tenant tables
(`ai_threads` and `ai_messages`, created by an Alembic migration). It reads no
environment variables: a field the database does not hold is its built-in
default. The settings are SYSTEM-scope, so all tenants share one provider and
key per slot (`chat`, `fast`, `vision`, `embedding`). API keys entered on the
settings page are encrypted with a key derived from `SM_SECRET_KEY` and stored
as `enc:v2:…` (rotatable, see `docs/secret-key-rotation.md` at the repo root).
Consumers call `sm_ai.contracts.resolve_model(tier=...)` or
`resolve_embedder()`, use `call()` for a single metered request, or register
Pydantic AI agents via `register_agent` to use the server-side thread store and
TanStack AI SSE streaming endpoints. Settings routes require `ai.manage`;
agent and thread routes enforce each agent's own permissions, roles, and scope
authorizer.

See [Code layout](code-layout.md) for the package and test areas.
