# workflows pages: approval link, approvals inbox, definitions (design)

Three pages on top of the workflows module (PR #559). Each ships as its own PR,
stacked in this order:

| PR | Branch | Base |
|---|---|---|
| A: approval page | `feat/workflows-approval-page` | `feat/issue-515-workflows` (#559) |
| B: approvals inbox | `feat/workflows-inbox` | A |
| C: definitions page | `feat/workflows-definitions` | B |

The stack is linear because all three touch the same `constants.py`, locales,
`views.py` and `module.py`; parallel branches would conflict on every merge.

## Goal & scope

**In**
- A. A page that opens from the link a workflow emails (`?t=<raw token>`). It
  shows what is being decided and has Approve/Reject plus an optional note.
  This page is what the docs' `link=f"/approve?t={token}"` example points at.
- B. "My approvals": every open wait the signed-in user may answer, across
  runs, each with Approve/Reject inline.
- C. "Definitions": every registered workflow with its version, previous
  versions, input model, run counts per status, last failure and a link to its
  runs.

**Out**
- Anonymous approval (see Decisions: sign-in required).
- Payload shapes other than `{approved, note}`. The admin form already sends
  only that, and `wait_for` reopens the token when a payload doesn't validate.
- Email delivery. Workflows send their own mail; we provide the link helper.
- Badges or counts in the sidebar.
- The #553 polish items.

## Approach

All three are Inertia pages in the existing admin console layout, served by
the module's view router, with JSON writes on the API router behind
`RequiresCsrf`.

Rejected alternatives:
- *A public page outside the console for A:* it would need a public layout,
  a bundled string catalogue (the module is `i18n_audience="admin"`), and
  CSRF for anonymous callers. It is only worth it if approvers have no
  account (see Decisions).
- *The inbox as a filter on the runs list:* the runs list needs
  `workflows.view`, which approvers often lack, and it lists runs, not
  waits.

## Design

### A. Approval page
- **Route.** `GET /admin/workflows/approve?t=<token>` (view router). It needs
  only a signed-in user, not `workflows.view`, so it sits on its own router
  without `require_view`. A signed-out visitor goes through the framework's
  login redirect and comes back to the same URL.
- **Lookup.** The page looks the token up by hash without consuming it
  (`tokens.get_token_by_hash` in the bound tenant).
  - It shows the details only when the token is open, its run is active and
    `actor_allowed(binding, user)` holds.
  - Any other case renders one "This link is no longer valid" state, so there
    is no oracle (the same rule as `resume`).
  - **Shown when valid:** workflow name, wait name, run started and initiator,
    expiry, the run's input as JSON, and a "View run" link when the user has
    `workflows.view`.
- **Write.** `POST /api/workflows/approve` with
  `{token, approved: StrictBool, note ≤ 2000}`. It calls
  `api.resume(db, token, payload, principal=actor)` and answers
  `{result: delivered | pending | not_found | not_ready}`, the same messages as
  the admin form. `not_ready` (the run is not yet waiting on this token's wait)
  consumes nothing; the page then shows "not ready" with a Reload button.
  - The token travels in the POST body, never in a query string to the API.
- **Hardening.**
  - The page response sets `Referrer-Policy: same-origin`, so the token
    never leaves the origin (and the language switch can redirect back).
  - The page is `Cache-Control: no-store`.
- **Helper.** `sm_workflows.contracts.approval_path(token) -> str` returns
  `/admin/workflows/approve?t=<urlencoded token>`. Workflows build their email
  link from it and prefix the host's public origin. The docs example changes
  to use it.
- **Demo.**
  - `POST /api/workflows/demo/start` starts `demo.approval` with
    `claims=["approval"]` and returns `approval_path` beside `run_id`.
  - The Runs page shows "Approval link" on the toast after a demo start, so QA
    and the e2e test have a real link.
  - The claim takes the `admin` role binding when `run.token` runs (the
    existing early-claim rule).

### B. Approvals inbox
- **Route.** `GET /admin/workflows/inbox?page=` (own router, signed-in only).
  - Page size 25. The newest open waits come first; expiring soonest is shown
    on each row.
- **Query** (`web/inbox.py`).
  - Tokens in the tenant that are open (not consumed, not expired), whose run
    is `waiting`, and whose binding matches the user: `user_id` = me, or
    `role` in my roles.
  - Unbound tokens appear only to holders of `workflows.resume`.
  - SQL narrows the candidates; `actor_allowed` gives the final answer, so the
    rule lives in one place.
- **Row.** Workflow name, wait name, run started, expires, binding ("You" /
  "Role admin" / "Anyone with the permission"), a note box and
  Approve/Reject, and "View run" when the user has `workflows.view`.
  - After an answer, the row says "delivered" and the list reloads.
- **Write.** `POST /api/workflows/inbox/{run_id}/{name}/resume`
  `{approved, note}`. It needs a signed-in user; for an unbound token it also
  needs `workflows.resume`, and otherwise the actor binding decides. Every
  refusal answers `not_found`.
  - The existing admin-form route keeps its `workflows.resume` requirement.
- **Menu.** "My approvals" in the System group, under "Workflows". It shows to
  every signed-in user (no permission), because approvers are often not
  workflow admins.
- **Empty state.** "Nothing is waiting for you."

### C. Definitions page
- **Route.** `GET /admin/workflows/definitions` (`require_view`).
- **Data** (`web/definitions.py`).
  - `list_definitions()` joined with one grouped count query:
    `(name, status) → n`, with stuck runs counted the same way the runs list
    counts them.
  - The latest failed run per name: `finished_at`, the error's first line and
    the run id.
- **Row.** Name, current version, previous versions ("v1, v2" or "—"), input
  model class name, counts as small status badges (only non-zero ones), last
  failure (time + message, linked to the run) and "View runs"
  (`/admin/workflows/?name=<name>`).
- **Orphans.** Names that have runs but no registered definition appear in a
  second table, "Not registered", with their counts. Those runs can't advance
  (the run detail already flags them).
- **Links.** The Runs page header gets a "Definitions" link, and each
  workflow name on the run page links to the definitions page.

### Shared
- New page constants (`PAGE_APPROVE`, `PAGE_INBOX`, `PAGE_DEFINITIONS`) and
  routes are registered before the `/{run_id}` catch-all.
- New keys go in `locales/en.json` and `de.json`. New files keep under the
  300-line cap.

## Decisions made (override any at approval)

1. **The approval page requires sign-in for every token.**
   - Unbound tokens still work for any signed-in user, so whoever holds the
     link can act.
   - Anonymous approval (external approvers without an account) is a separate
     public page and could be a later PR.
2. **The approval page lives under `/admin/workflows/approve`**, not
   `/approve`, so the module owns its URL. `approval_path()` hides the path
   from workflow authors.
3. **The inbox shows to every signed-in user.** Unbound waits show only to
   `workflows.resume` holders, matching who may answer them today.
4. **The demo start returns an approval link**, so the approval page can be
   exercised without email.
5. **Definitions counts cover all versions of a name together**; the run list
   filter is by name only, so the link matches.
6. **Linear stack A → B → C.** Each PR runs `/shipit` with `--stack-base` and
   is restacked after the PR below it merges.

## Testing
- **Python (per PR):**
  - Endpoint tests for each route. They cover permissions (signed out,
    approver without `workflows.view`, admin) and the token states: valid,
    expired, consumed, wrong actor, other tenant, cancelled run. Each invalid
    state gets the same answer.
  - The inbox binding rules: user, role, unbound with and without
    `workflows.resume`.
  - Definitions counts, last failure and orphans.
- **Vitest:** each page renders its states (valid, invalid and empty, and the
  delivered message) in en and de.
- **E2E:**
  - A: start the demo through the API, open the returned link, approve, and
    see the run completed.
  - B: start a demo, open the inbox, approve inline.
  - C: the definitions page lists `demo.approval` with counts, and "View runs"
    filters the list.
- **QA (`/shipit`):** each page in the browser in EN and DE, as an admin and
  as a non-admin user with the approver role. It also checks reused and
  expired links and a double answer.

## Risks
- **The login redirect may drop the query string.** If it does, A needs the
  framework to keep `next` with its query (an upstream issue), or the page
  stores the token in session storage first.
- **The early claim plus `run.token` binding must survive replay.** It is
  already covered by engine tests, and the demo depends on it.
- **The SQLite lock delays (#1378)** hit the new POSTs the same way they hit
  the admin form. The e2e tests use the same 30 s allowance.
