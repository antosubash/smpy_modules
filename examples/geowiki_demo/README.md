# GeoWiki Demo (`examples/geowiki_demo`)

A runnable sample SimpleModule that consumes `simple_module_ai` exclusively through
`sm_ai.contracts` and implements a complete **GeoWiki Land-Cover Verification** workflow
(`open` → `submitted` → `accepted` / `to_fix`) for Austrian parcels (`P-42`, `P-43`, `P-44`).

See [`modules/ai/docs/extending.md`](../../modules/ai/docs/extending.md) for the full extension
point and best-practices guide.

## What it demonstrates

- **Agent registration (`register_agent`):** Registers `geowiki_demo.assistant` in `on_startup(app)`
  with per-agent guardrails (`max_requests=10`, `max_tokens=16_000`).
- **Dynamic dependencies & instructions (`deps_factory` + `@agent.instructions`):** Injects the
  user's selected parcel and campaign from `request_metadata` into every turn.
- **Scope authorization (`authorize_scope`):** Restricts threads to valid GeoWiki campaigns
  (`scope_type="campaign"`, `scope_id="evotrain-2026"`).
- **Server-side attachment refs (`attachment_resolver`):** Resolves `parcel:<id>/sentinel2` into
  authorized Sentinel-2 RGB PNG bytes (`BinaryContent`).
- **Permission-gated tools (`PermissionedToolset` + `ToolPolicy`):**
  - Labeler (`geowiki_demo.label`): `list_campaign_parcels`, `get_parcel_info`,
    `propose_delineation`, `submit_annotation` (HITL).
  - Reviewer (`geowiki_demo.review`): `accept_annotation` (HITL), `reject_annotation` (HITL).
- **Live AG-UI custom events (`CustomEventEmitter`):** Tools emit `map.highlight`, `map.proposal`,
  and `parcel.updated` over SSE to update the interactive SVG parcel map in real time.
- **Human-in-the-loop (HITL) approvals:** Submitting, accepting, or rejecting an annotation pauses
  the run and renders an inline **Approve / Deny** card before mutating parcel state.
- **Single-call `fast` & `vision` tiers (`sm_ai.contracts.call` + `RequiresAiRequest`):**
  `POST /api/geowiki-demo/parcels/{id}/quick-classify` (`fast`) and
  `POST /api/geowiki-demo/parcels/{id}/inspect-patch` (`vision`).
- **Embeddings (`resolve_embedder` + `embedding_dim`):**
  `POST /api/geowiki-demo/parcels/{id}/embed`.

## Running locally

1. Install workspace dependencies and regenerate Inertia pages:
   ```bash
   make install && make gen-pages && make migrate
   ```
2. Boot the demo host (`make dev`), sign in as admin, configure a provider in `/ai/`, and open
   **GeoWiki Demo** (`/geowiki-demo/`) in the sidebar.
3. Run the module's deterministic unit tests (no live LLM required):
   ```bash
   uv run pytest examples/geowiki_demo/tests/ -v
   ```
