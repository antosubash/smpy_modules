# Extending `simple_module_chat` — Extension Points & Best Practices

This guide documents how sibling SimpleModules and downstream host applications
extend the generic `chat.assistant` workspace assistant through `sm_chat.contracts`,
along with production security and privacy invariants.

---

## Extension map

| # | Extension point | Contract import (`sm_chat.contracts` / `sm_ai.contracts`) | Purpose |
|---|---|---|---|
| 1 | Soft-optional startup registration | `register_chat_provider`, `ChatProvider` | Plug tools into `chat.assistant` without requiring `simple_module_chat` at install time |
| 2 | Read-only workspace tools | `FunctionToolset(sequential=True)`, `ChatContext`, `ToolPolicy` | Expose tenant-scoped, permission-gated reads to the model |
| 3 | HITL draft-creating tools | `ToolPolicy(requires_approval=True, approval_metadata=...)` | Pause before creating drafts until the user explicitly approves |
| 4 | Active-screen context | `ChatProvider.context_resolver` | Inject safe metadata about the item currently open in the console |
| 5 | Starter prompt chips | `ChatSuggestedPrompt` | Surface permission-filtered quick prompts in the empty state |
| 6 | Security & privacy guardrails | `tenant_scope`, `ResourcePolicy`, `PermissionedToolset` | Fail-closed multi-tenancy, zero PII exposure, and single-session safety |

---

## 1. Register a custom `ChatProvider` in `on_startup`

Always import `simple_module_chat` inside a soft-optional helper so your module or
host app continues to boot cleanly when the `[chat]` extra is not installed.
`register_chat_provider(app, provider, replace=True)` stores providers on
`app.state` and works regardless of module startup order.

```python
from fastapi import FastAPI
from simple_module_core.modules.module import ModuleBase, ModuleMeta


def register_chat_provider_if_installed(app: FastAPI) -> None:
    """Register the Inventory chat provider when ``simple_module_chat`` is installed."""
    try:
        from sm_ai.contracts import ToolPolicy as _ToolPolicy  # noqa: F401
        from sm_chat.contracts import register_chat_provider
    except ImportError:
        return
    register_chat_provider(app, build_chat_provider(), replace=True)


class InventoryModule(ModuleBase):
    meta = ModuleMeta(
        name="Inventory",
        route_prefix="/api/inventory",
        view_prefix="/admin/inventory",
        version="0.1.0",
        i18n_audience="admin",
        requires_framework=">=1.0,<2.0",
    )

    async def on_startup(self, app: FastAPI) -> None:
        register_chat_provider_if_installed(app)
```

For a host-specific provider that does not belong to a reusable module, call
`register_chat_provider_if_installed(app)` right after `create_app()` in your
host entrypoint.

**Best practices:**
- Never store providers or database state in module-level globals —
  `register_chat_provider(app, ...)` scopes registrations to `app.state`.
- Use a short, lowercase `provider.id` (e.g. `"inventory"`). Every tool is
  exposed to the LLM as `<provider.id>__<tool_name>` (for example,
  `inventory__list_items`).
- Always import sibling modules exclusively through their `.contracts` package.

---

## 2. Build read-only tools with `FunctionToolset(sequential=True)`

Use `FunctionToolset(sequential=True)` whenever tools share the request's
`AsyncSession` (`ctx.deps.ai_context.session`). SQLAlchemy's async session does
not allow concurrent queries on the same connection; `sequential=True` ensures
Pydantic AI executes tool calls one after another even when the model emits
parallel tool calls.

```python
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset
from sm_ai.contracts import ToolPolicy
from sm_chat.contracts import ChatContext, ChatProvider
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from my_app.inventory.models import InventoryItem
from my_app.inventory.tenancy import tenant_scope


def _require_session(ctx: RunContext[ChatContext]) -> AsyncSession:
    session = ctx.deps.ai_context.session
    if session is None:
        raise RuntimeError("Inventory chat tools require an active database session.")
    return session


def build_chat_provider() -> ChatProvider:
    toolset: FunctionToolset[ChatContext] = FunctionToolset(sequential=True)

    @toolset.tool
    async def list_items(
        ctx: RunContext[ChatContext],
        status: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List inventory items in the current tenant."""
        db = _require_session(ctx)
        clamped = 20 if limit <= 0 else min(limit, 50)
        stmt = select(InventoryItem).order_by(col(InventoryItem.updated_at).desc()).limit(clamped)
        if status and status.strip():
            stmt = stmt.where(col(InventoryItem.status) == status.strip().lower())
        with tenant_scope(ctx.deps.ai_context.tenant_id):
            rows = list((await db.execute(stmt)).scalars().all())
        return [
            {
                "id": str(item.id),
                "name": item.name,
                "status": item.status,
                "admin_url": f"/admin/inventory/items/{item.id}",
            }
            for item in rows
        ]

    read_policy = ToolPolicy(permissions=("inventory.view",))
    return ChatProvider(
        id="inventory",
        title="Inventory",
        instructions=(
            "You can inspect Inventory items and propose new draft items. "
            "Always include the clickable admin_url when referring to an item."
        ),
        toolset=toolset,
        policies={"list_items": read_policy},
    )
```

**Best practices:**
- Clamp every `limit` argument (e.g. `1..50`) and truncate long text fields
  before returning them to the model.
- Return a relative `admin_url` on each item so the assistant can render
  clickable Markdown links to the console screen.
- Leave `default_policy=None` on `ChatProvider` — `CompositeChatToolset` wraps
  every provider in a fail-closed `PermissionedToolset`, so any tool omitted
  from `policies` is hidden and denied automatically.

---

## 3. Add HITL draft-creating tools (`requires_approval=True`)

State-mutating tools must create **drafts only** (never publish, send, or
delete) and require explicit human approval via `ToolPolicy(requires_approval=True)`.

```python
    @toolset.tool
    async def create_draft_item(
        ctx: RunContext[ChatContext],
        name: str,
        summary: str = "",
    ) -> dict[str, Any]:
        """Create a new DRAFT inventory item (never published)."""
        db = _require_session(ctx)
        with tenant_scope(ctx.deps.ai_context.tenant_id):
            item = InventoryItem(name=name.strip(), summary=summary.strip(), status="draft")
            db.add(item)
            await db.flush()
            await db.refresh(item)
        return {
            "id": str(item.id),
            "name": item.name,
            "status": "draft",
            "admin_url": f"/admin/inventory/items/{item.id}",
        }
```

Bind it with an approval policy in `ChatProvider.policies`:

```python
    draft_policy = ToolPolicy(
        permissions=("inventory.edit",),
        requires_approval=True,
        approval_metadata={"module": "inventory", "action": "create_draft_item"},
    )
    policies = {
        "list_items": read_policy,
        "create_draft_item": draft_policy,
    }
```

When the model calls `inventory__create_draft_item`, `simple_module_ai` pauses
the run, persists `pending_approval` server-side, and renders an **Approve /
Deny** card in `<ChatPanel />`. Resuming after approval costs **0** extra
`ai.requests` units.

---

## 4. Add a `context_resolver` for active-screen awareness

When a user opens the floating `<ChatDrawerHost />` while viewing a specific
item in the console, `chat.assistant` passes `current_path` (from Inertia's
`page.url`) to each permitted provider's `context_resolver(chat_ctx, current_path)`.

Return a concise, safe plain-text summary when the path matches one of your
screens, or `None` otherwise:

```python
import re
from urllib.parse import urlsplit

from sm_ai.contracts import ToolPolicy
from sm_chat.contracts import ChatContext

_ITEM_PATH_RE = re.compile(r"^/admin/inventory/items/(\d+)(?:/edit)?/?$")


async def resolve_item_context(chat_ctx: ChatContext, current_path: str) -> str | None:
    match = _ITEM_PATH_RE.match(urlsplit(current_path).path)
    if match is None:
        return None
    ai_ctx = chat_ctx.ai_context
    if (
        ai_ctx.session is None
        or not ai_ctx.tenant_id
        or not ToolPolicy(permissions=("inventory.view",)).is_allowed(ai_ctx)
    ):
        return None
    with tenant_scope(ai_ctx.tenant_id):
        item = await ai_ctx.session.get(InventoryItem, int(match.group(1)))
    if item is None:
        return None
    return (
        f"The user is currently viewing Inventory item #{item.id} "
        f"(item_id={item.id}, name={item.name!r}, status={item.status})."
    )
```

Attach it to your `ChatProvider`:

```python
ChatProvider(
    ...,
    context_resolver=resolve_item_context,
)
```

**Rules for `context_resolver`:**
- Parse `current_path` with `urllib.parse.urlsplit(...)` so query parameters do
  not break path matching (or read query parameters explicitly when your screen
  identifies resources via `?property=...`).
- Re-check permissions, `ResourcePolicy` / ownership filters, and tenant scope
  inside the resolver — never assume `current_path` is trustworthy.
- Return `None` on non-matching routes, missing rows, or unauthorized access.
- Never include PII, secrets, or raw file storage keys in the returned string.

---

## 5. Add `suggested_prompts`

`ChatSuggestedPrompt` chips appear in the empty state of `/chat/` and the
drawer. `GET /api/chat/context` filters them server-side against the user's
effective permissions so users only see prompts they can actually run.

```python
from sm_chat.contracts import ChatSuggestedPrompt

suggested_prompts = (
    ChatSuggestedPrompt(
        id="inventory.list_recent",
        label="Show recent inventory items",
        prompt="List our most recently updated inventory items and their status.",
        required_permissions=("inventory.view",),
    ),
    ChatSuggestedPrompt(
        id="inventory.draft_item",
        label="Create a draft inventory item",
        prompt="Help me create a draft inventory item.",
        required_permissions=("inventory.view", "inventory.edit"),
    ),
)
```

Namespace every `id` as `<provider.id>.<name>` to avoid collisions across
providers.

---

## 6. Security & privacy checklist

Before shipping a new `ChatProvider`, verify every item below:

- **Tenant scoping (fail-closed):** Wrap every ORM read/write in your module's
  `tenant_scope(ctx.deps.ai_context.tenant_id)` or filter explicitly on
  `col(Model.tenant_id) == tenant_id`. Refuse execution if `tenant_id` is empty.
- **Permission & resource policy parity:** Gate every tool in `policies` with
  `ToolPolicy(permissions=(...))` AND apply row-level `ResourcePolicy.filter` /
  ownership / draft visibility checks inside tools and `context_resolver` (e.g.
  hide unpublished drafts from view-only users, enforce collection/calendar
  sharing policies).
- **Zero PII exposure:** Never return user, subscriber, visitor, uploader, or
  attendee names, email addresses, IP addresses, session tokens, or raw storage
  keys/URLs from tools or `context_resolver`. Return editorial metadata and
  aggregate counts only.
- **Draft-only writes + HITL:** Any mutating tool must create drafts only and
  set `requires_approval=True` with descriptive `approval_metadata`. Never expose
  publish, send, schedule, or delete tools to the assistant.
- **Single-session concurrency safety:** Always instantiate
  `FunctionToolset(sequential=True)` when tools use `ctx.deps.ai_context.session`.
- **Automated coverage:** Write unit tests covering idempotent registration,
  permission gating, HITL `ApprovalRequired` + approved execution, cross-tenant
  isolation, no-PII assertions, and `context_resolver` (matching route,
  non-matching route, unauthorized, and cross-tenant returning `None`).

---

## Placing or hiding the drawer trigger

`<ChatDrawerHost />` renders its trigger as `fixed right-5 bottom-5 z-40`. Mount
it with props to move or hide it per page:

```tsx
<ChatDrawerHost
  initialPage={props.initialPage}
  triggerClassName="bottom-24"
  hideOn={(page) => page.component === 'Map/Index'}
/>
```

- `triggerClassName` is merged over the default placement (`cn`), so `bottom-24`
  replaces `bottom-5`.
- `hideOn(page)` is evaluated for each page where the drawer would otherwise
  show (chat enabled, not `/chat`, no `chatTrigger: false`). The trigger and the
  `Ctrl/Cmd + Shift + K` shortcut are off while it returns `true`, as on `/chat`.
- A server-rendered page can opt out without app code by sharing the page prop
  `chatTrigger: false`.
