# simple_module_chat

Generic cross-module workspace chat assistant for `simple_module_python`
applications, built on `simple_module_ai`.

Signed-in console users get a dedicated `/chat` workspace and an optional
slide-over drawer across authenticated console screens. Any module — in-repo or
host-specific — can plug tools, instructions, suggested prompts, and page
context resolvers into the assistant through `sm_chat.contracts` without
coupling `simple_module_chat` to sibling packages.

## Install

```bash
uv add simple_module_chat
```

`simple_module_chat` depends on `simple_module_ai` and reuses its `ai_threads`,
`ai_messages`, SSE streaming, HITL approval flow, guardrails, and billing
metering. No additional database tables or Alembic migrations are required.

## Usage

The module auto-registers via the `simple_module` entry point (`chat =
"sm_chat.module:ChatModule"`) and registers the `chat.assistant` agent with
`simple_module_ai` during startup.

### Registering a chat provider

Modules or host applications register tools in `on_startup` (or after
`create_app()`) regardless of startup order:

```python
from pydantic_ai.toolsets import FunctionToolset
from sm_ai.contracts import ToolPolicy
from sm_chat.contracts import ChatContext, ChatProvider, ChatSuggestedPrompt, register_chat_provider

toolset: FunctionToolset[ChatContext] = FunctionToolset()


@toolset.tool
async def list_items(ctx) -> list[dict[str, str]]:
    return [{"id": "1", "title": "Example"}]


register_chat_provider(
    app,
    ChatProvider(
        id="example",
        title="Example",
        instructions="Use list_items to inspect workspace items.",
        toolset=toolset,
        policies={"list_items": ToolPolicy(permissions=("example.view",))},
        suggested_prompts=(
            ChatSuggestedPrompt(
                id="list-items",
                label="List items",
                prompt="Show me the current items.",
                required_permissions=("example.view",),
            ),
        ),
    ),
)
```

Every tool is exposed to the model as `<provider.id>__<tool_name>` and gated
fail-closed through `PermissionedToolset`.

See [docs/extending.md](docs/extending.md) for copy-paste recipes covering
soft-optional registration, read tools, HITL draft actions, active-screen
`context_resolver`s, suggested prompts, and the security/privacy checklist.

## Permissions

| Permission | Description | Default roles |
| --- | --- | --- |
| `chat.use` | Access `/chat`, `/api/chat/context`, and the `chat.assistant` agent | `admin`, `editor`, `viewer` |

Underlying module tools continue to enforce their own permissions and HITL
approval policies.

## Settings

Configured via the database-backed `ChatSettings` (`sm_chat`):

| Setting | Default | Description |
| --- | --- | --- |
| `drawer_enabled` | `true` | Show the floating assistant drawer on authenticated console pages |
| `system_prompt_extra` | `""` | Optional workspace-specific guidance appended to the assistant prompt |
| `max_requests` | `12` | Maximum LLM round-trips per turn (clamped to `sm_ai` global limits) |
| `max_tokens` | `32000` | Maximum tokens per turn (clamped to `sm_ai` global limits) |

## Routes

- `GET /chat` — Console chat workspace (Inertia page `Chat/Index`, requires `chat.use`)
- `GET /api/chat/context` — Permitted providers, suggested prompts, and drawer/AI status (requires `chat.use`)
