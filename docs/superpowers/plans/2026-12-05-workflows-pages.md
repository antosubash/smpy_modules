# Workflows pages (approval, inbox, definitions) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Three Inertia pages on the workflows module, each its own stacked PR:
an approval page opened from an emailed token link, a "My approvals" inbox,
and a definitions page.

**Architecture:** Each page is an Inertia view (Python props builder in
`sm_workflows/web/<page>.py` + route) plus a TSX page in
`sm_workflows/pages/`. Writes are JSON endpoints on the CSRF-checked API
router that reuse `sm_workflows.api.resume` / `resume_by_name` and
`actor_allowed`. No schema change.

**Tech Stack:** FastAPI, SQLModel/SQLAlchemy async, simple_module_inertia,
React + `@simple-module-py/ui`, i18next keys derived from `locales/en.json`,
pytest, vitest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-05-workflows-pages-design.md`

## Global Constraints

- Python 3.12 floor; every file under 300 lines (`scripts/check_file_size.py`).
- Permissions, roles, Inertia page names and routes are named constants in
  `sm_workflows/core/constants.py` (`scripts/check_hardcoded_strings.py`).
- Every UI string goes through `t(keys.workflows.<section>.<key>)`, in both
  `locales/en.json` and `locales/de.json`; no `defaultValue`.
- SQLModel columns in queries go through `sqlmodel.col()`.
- Every invalid token state answers the same way (no oracle). Resume results
  are `delivered | pending | not_found`.
- New view routes are registered before the `/{run_id}` catch-all.
- Notes ≤ `constants.MAX_NOTE_LEN` (2000); `approved` is `StrictBool`.
- Commits end with `Claude-Session: https://claude.ai/code/session_01KvSLu7XNAF3RL5Zd36YdP2`.

## Review Focus

1. A signed-in user whose role doesn't match the token's binding opens a
   valid link: they see the same "no longer valid" state as for a bad token,
   and their POST answers `not_found`.
2. The same link is opened in two tabs and answered twice: the second answer
   says the wait is no longer open, and the run completes once.
3. An approver without `workflows.view` uses the approval page and the
   inbox: both work, and neither shows a "View run" link they can't follow.
4. An unbound wait in the inbox: a user without `workflows.resume` doesn't
   see it and can't answer it through the inbox endpoint.
5. A run whose workflow is no longer registered: the definitions page lists
   its name under "Not registered", and the page doesn't crash.

---

## PR A: approval page (branch `feat/workflows-approval-page`, base `feat/issue-515-workflows`)

### Task A1: `approval_path` helper and token lookup

**Files:**
- Modify: `modules/workflows/sm_workflows/core/constants.py` (`APPROVE_VIEW_PATH = ADMIN_VIEW_PREFIX + "/approve"`, `PAGE_APPROVE = "Workflows/Approve"`, `TOKEN_QUERY = "t"`, `MAX_TOKEN_LEN`)
- Modify: `modules/workflows/sm_workflows/contracts/__init__.py` (export `approval_path`)
- Create: `modules/workflows/sm_workflows/web/approve.py` (props builder)
- Test: `modules/workflows/tests/web/test_approve.py`

**Interfaces:**
- Produces: `approval_path(token: str) -> str` → `"/admin/workflows/approve?t=" + quote(token, safe="")`.
- Produces: `async def approve_props(db, tenant: str, raw: str | None, principal) -> dict` returning `{"valid": False}` or `{"valid": True, "token": raw, "wait": {...name, expires_at, binding}, "run": {...id, name, version, created_at, initiator_user_id, input}, "can": {"view": bool}}`. It is valid only when the token row exists in the tenant, is not consumed or expired, the run status is in `ACTIVE`, and `actor_allowed(row.user_id, row.role, Actor.of(principal))` holds.

- [ ] Write tests: `approval_path` round-trips a token with `+/=`; props are valid for a fresh demo-like token; props are `{"valid": False}` for unknown, expired, consumed, wrong role, other tenant, cancelled run and empty `t`, and every invalid case has the same key set.
- [ ] Implement, using `tokens.get_token_by_hash(db, tokens.hash_token(raw), tenant)`.
- [ ] Run `uv run --project host pytest modules/workflows/tests/web/test_approve.py -q` → pass. Commit `feat(workflows): approval_path and approval page props`.

### Task A2: routes

**Files:**
- Modify: `modules/workflows/sm_workflows/web/endpoints/views.py` (a second router `approver_router` with only a signed-in dependency, registered before `router`; `GET /approve` with `t: str | None = Query(max_length=MAX_TOKEN_LEN)`; the response sets `Referrer-Policy: no-referrer` and `Cache-Control: no-store`)
- Modify: `modules/workflows/sm_workflows/web/endpoints/actions_api.py` (`POST /approve`, body `ApproveBody{token: str (1..MAX_TOKEN_LEN), approved: StrictBool, note}`, signed-in only, calls `api.resume(db, token, payload, principal=actor)`, commits, returns `{"result": _result(...)}`)
- Modify: `modules/workflows/sm_workflows/module.py` (include the new router)
- Test: extend `tests/web/test_approve.py`

- [ ] Tests:
  - Signed-out GET answers 401 (sign-in page) and signed-out POST answers 401.
  - A user without `workflows.view` but holding the bound role gets 200 with valid props, and their POST answers `delivered`.
  - A second POST with the same token answers `not_found`.
  - The response headers carry `no-referrer` and `no-store`.
  - The existing `/{run_id}` route still answers 404 for unknown ids.
- [ ] Implement; find the "signed-in only" dependency the framework offers (see how `deps.py` builds `CurrentActor`). Commit `feat(workflows): approval page routes`.

### Task A3: Approve page (TSX) and demo link

**Files:**
- Create: `modules/workflows/sm_workflows/pages/Approve.tsx` (layout like `Run.tsx`; valid state: heading with the workflow name, details list, `JsonBlock` for the input, note textarea plus Approve/Reject posting `{token, approved, note}`, the outcome messages reused from `ApproveForm`; invalid state: a single "This link is no longer valid" panel with a link to the inbox later, for now to `/`)
- Modify: `modules/workflows/sm_workflows/index.ts` (register the page), `ui/utils/api.ts` (`approve(token, approved, note)`), `locales/en.json` and `de.json` (`approve.*` keys)
- Modify: `actions_api.py` `start_demo`: `claims=[constants.DEMO_APPROVAL_WAIT]` and return `approval_path`; `pages/Runs.tsx`: after a demo start, navigate to the run as today (keep that) and keep the link available. The e2e test reads it from the API response.
- Modify: `modules/workflows/docs/authoring.md` and the design example to use `approval_path(token)`.
- Test: `modules/workflows/sm_workflows/ui/Approve.test.tsx` (valid renders details and buttons; invalid renders the single message; delivered message after a successful post; German strings), `tests/web/test_actions.py` (demo start returns `approval_path` that opens a valid approval page for an admin).

- [ ] Write the tests, implement, run `npx vitest run modules/workflows` and the Python web tests. Commit `feat(workflows): approval page`.

### Task A4: e2e and docs

**Files:**
- Create: `tests/e2e/workflows-approve.spec.ts`: log in; `POST /api/workflows/demo/start` through `page.request` (with the CSRF header the other specs use); poll `GET /api/workflows/runs/<id>` until the status is `waiting` (≤30 s); open `approval_path`; fill the note; Approve; expect "Your answer was delivered." (30 s timeout, see #1378); open the same link again and expect "no longer valid"; the run API shows `completed`.
- Modify: `modules/workflows/docs/operations.md` (approval page, the sign-in requirement, the note that login does not return to the link until simple_module_python#1394), `CHANGELOG.md` (unreleased entry).

- [ ] Run the spec with `E2E_API_PORT=8766 E2E_UI_PORT=5766 npx playwright test tests/e2e/workflows-approve.spec.ts` → pass. Commit.

## PR B: approvals inbox (branch `feat/workflows-inbox`, base `feat/workflows-approval-page`)

### Task B1: inbox query

**Files:** Create `sm_workflows/web/inbox.py`; constants `PAGE_INBOX`, `INBOX_VIEW_PATH`, `MENU_INBOX_*`; test `tests/web/test_inbox.py`.

**Interfaces:**
- Produces: `async def inbox_props(db, tenant, principal, page: int) -> dict` → `{"items": [{"run_id", "workflow", "version", "wait", "created_at", "expires_at", "binding": {"user": bool, "role": str | None}}], "page", "pages", "total", "can": {"view": bool}}`.
- Rule: open token (not consumed, `expires_at > now`), run status `waiting`, and (`user_id == principal.id` or `role in principal.roles` or (unbound and `principal.has(PERM_RESUME)`)), then `actor_allowed` as the final check. Newest token first, 25 per page.

- [ ] Tests: each binding case; an expired token, a consumed token and a cancelled run are excluded; other tenants are excluded; pagination at 25/26. Implement. Commit.

### Task B2: inbox routes, resume endpoint, menu

**Files:** `views.py` (`GET /inbox` on the signed-in router), `actions_api.py` (`POST /inbox/{run_id}/{name}/resume`: signed in; when the token is unbound, also require `PERM_RESUME`, else `not_found`; otherwise `api.resume_by_name`), `module.py` (menu item with no permissions, ordered after Workflows), test `tests/web/test_inbox.py`.

- [ ] Tests: role approver without view or resume answers a role-bound wait → `delivered`; the same user on an unbound wait → `not_found`; a signed-out user gets 401; the menu item is visible to a plain signed-in user. Implement. Commit.

### Task B3: Inbox page

**Files:** `pages/Inbox.tsx` (table of waits; each row has a compact `ApproveForm`-style note and buttons; delivered rows show the message, then `router.reload({only: ['items','page','pages','total']})`; empty state; pagination like `Runs.tsx`), `index.ts`, `api.ts`, locales (`inbox.*`), test `ui/Inbox.test.tsx`, e2e `tests/e2e/workflows-inbox.spec.ts` (start a demo, wait for `waiting`, open the inbox, approve that row, see the row leave or show delivered, the run API shows completed). Also change the Approve page's invalid state link to the inbox. CHANGELOG entry.

- [ ] Tests first, implement, run vitest and the spec. Commit.

## PR C: definitions page (branch `feat/workflows-definitions`, base `feat/workflows-inbox`)

### Task C1: definitions query and route

**Files:** Create `sm_workflows/web/definitions.py`; constants `PAGE_DEFINITIONS`, `DEFINITIONS_VIEW_PATH`; `views.py` `GET /definitions` on the `require_view` router (before `/{run_id}`); test `tests/web/test_definitions.py`.

**Interfaces:**
- Produces: `async def definitions_props(db, tenant) -> dict` → `{"definitions": [{"name", "version", "previous_versions": [int], "input_model": str, "counts": {status: n}, "stuck": n, "last_failure": {"run_id", "at", "message"} | None}], "orphans": [{"name", "counts", "stuck"}]}`, sorted by name.
- Counts: one grouped query `(name, status) → n` in the tenant; stuck uses `queries._stuck` (make it public as `stuck_clause` if needed). Last failure: the newest `failed` run per name, with the message taken as the first line of `error.message` (or `str(error)`), truncated to 200 characters.

- [ ] Tests: counts per status across versions; stuck counted; last failure picks the newest; a run of an unregistered name lands in orphans; tenant isolation; a viewer without view permission gets 403. Implement. Commit.

### Task C2: Definitions page and links

**Files:** `pages/Definitions.tsx` (table: name, `v{version}`, previous versions or "—", input model, non-zero status badges using `RunStatusBadge`, last failure linked to the run, "View runs" → `/admin/workflows/?name=<name>`; a second "Not registered" table only when orphans exist; empty state), `pages/Runs.tsx` (a "Definitions" link in the header), `pages/Run.tsx` (workflow name links to the definitions page), `index.ts`, locales (`definitions.*`), test `ui/Definitions.test.tsx`, e2e `tests/e2e/workflows-definitions.spec.ts` (`demo.approval` is listed, and "View runs" lands on the filtered list). CHANGELOG entry.

- [ ] Tests first, implement, run vitest and the spec. Commit.

## Per-PR finish

For each PR: `make lint`, `make typecheck`, targeted pytest for workflows,
vitest for workflows, the new e2e spec; then `/shipit … --stack-base <base
branch>`; PR body links the design and this plan.
