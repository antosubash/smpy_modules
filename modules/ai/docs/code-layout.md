# Code layout

`sm_ai` follows the repo's [module layout](../../../docs/module-layout.md).

| Path | Responsibility |
| --- | --- |
| `module.py` | The `simple_module` entry point; stays at the package root |
| `contracts/` | The stable Python surface other modules consume, including schemas, slot status, single-call execution and errors |
| `locales/`, `pages/` | Catalogues and Inertia pages discovered by the host |
| `core/` | Constants, encryption, DB-backed settings, worker hydration, shared service state, tenancy (`core/tenancy/`), and the base-URL address rules (`url_safety.py`, a copy of images' guard) |
| `models/thread.py` | SQLModel tables for persisted agent threads (`ai_threads`) and messages (`ai_messages`), managed via Alembic migrations |
| `agents/` | Agent registry, role-gated toolsets, attachments, and Pydantic AI runtime (`run_agent`, `stream_agent`) |
| `streaming/` | TanStack AI / AG-UI SSE event encoding, stream translation, and turn payload parsing |
| `threads/` | Server-side thread store (`SqlModelThreadStore`), message serialization, and idle thread retention |
| `tasks.py`, `task_config.py` | Optional Celery periodic task and schedule config for expired idle thread retention |
| `connections/` | Provider model resolution and model discovery, and the base-URL guard: `base_url.py` (save and build checks) and `pinned.py` (the address-pinned HTTP client), `clients.py` (one shared client per event loop and origin) |
| `metering/requests.py` | Optional billing integration for HTTP and worker AI requests |
| `web/` | Signed-in AI shared props, settings service, request dependencies, CSRF, endpoints and the probe failure classes (`probe_errors.py`) |
| `ui/` | Components and frontend utilities, with their unit tests beside them |

Area initializers contain only docstrings. Import an implementation module
rather than running sibling initialization through an area import.

Python tests mirror these areas under `tests/`; `tests/core/` also holds boot,
contract and discovery checks. Shared stubs and worker helpers live in
`tests/support/`. The module defines two tables (`ai_threads` and `ai_messages`
in `models/thread.py`, applied via Alembic migrations) and an optional Celery
retention task (`tasks.py`, `task_config.py`); consumers can still call
`sm_ai.contracts` directly from their own workers.
