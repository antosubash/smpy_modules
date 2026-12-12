# Operating workflows

## Worker and queue

Runs advance on the Celery queue `workflows`, with two tasks:

- `workflows.advance(run_id)`: one replay pass of one run.
- `workflows.sweep`: the watchdog below.

`make worker` serves the canonical queue list in `scripts/worker_queues.py`
(including `workflows`). A
production worker must serve `workflows` and have every definition module
installed and listed under the `simple_module_workflows.definitions`
[entry-point group](authoring.md#entry-point-group), because workers never
build the app. The worker needs the root secret (`SM_SECRET_KEY`, or the
stored `host.secret_key` row) to mint and verify tokens, and refuses to run
a `token()` step without one.

For local work without a worker, `SM_BG_TASKS_TASK_ALWAYS_EAGER=true` runs the
tasks inline. A task published from a request runs on a background thread with
its own event loop (and its own pool-less engine and leases), so the request
returns at once; a failure there is logged and the sweep picks the run up again.
On SQLite, concurrent requests can still hit `database is locked` in this mode
(simple_module_python#1378); use Postgres or a worker for anything concurrent.

## The sweep

Celery beat runs `workflows.sweep` every 30 s (queue `workflows`, expires after
25 s). Hosts on `SM_IN_PROCESS_SCHEDULER` with no beat get the same sweep from
the framework `ScheduledJob` named `workflows.sweep` (platform scope). It reads
the tenants that have active runs, then works one tenant at a time, each
under its own tenant, up to 500 rows of each kind per tenant per pass. It
recovers:

| Case | Action |
| --- | --- |
| `sleeping` / `waiting` with `wake_at` passed (due sleeps, backoffs, wait timeouts) | advance enqueued |
| `pending` not touched for 60 s (the first advance was lost) | relaunched |
| `waiting` whose delivered payload's advance was lost (token consumed, run untouched 60 s) | relaunched |
| `running` with no heartbeat for 15 min | relaunched; once it has had 5 advances since it last suspended, failed with `stuck` |

A resent run has its `updated_at` reset, so it is resent at most once per 60 s.
A run whose definition has disappeared is still woken; its advance dead-letters
it with `definition_missing`.

## Approval page

A workflow emails an approver the link `approval_path(token)`
(`/admin/workflows/approve?t=<token>`, from `sm_workflows.contracts`; prefix
the host's public origin). The page is for any signed-in user, with or without
`workflows.view`: it shows the workflow, the wait, its expiry and the run's
input, and posts `{token, approved, note}` to `POST /api/workflows/approve`.
The token travels in the body, and the page sends `Referrer-Policy: same-origin`
(the token never leaves the origin, and the top bar's language switch can
redirect back to the page) and `Cache-Control: no-store`.

- **Sign-in is required** for every token, bound or not. An unbound token works
  for any signed-in user who holds the link; a bound one needs the matching
  user or role (the same `actor_allowed` rule as `resume`).
- **Every unusable link looks the same**: unknown, expired, answered, another
  tenant's, a cancelled or finished run, or a binding that excludes the viewer
  all render "This link is no longer valid", and the POST answers `not_found`.
  Nothing tells a stranger which tokens exist.
- **Not ready yet.** An open token is answered only once its run is parked on
  that token's wait (run `waiting`, the wait step open). A signed-in actor the
  binding allows who opens the link earlier (the run is still sleeping or
  pending, as with the demo's early claim) sees "This request isn't ready yet"
  with a Reload button, and the POST answers `not_ready` without consuming the
  token. The engine's own `resume` still buffers an early answer; this guard is
  only on the page and `POST /api/workflows/approve`.
- **Sign-in returns to the link.** A signed-out visitor is sent to the sign-in
  page and, after signing in, back to the approval link.
- The demo's "Start demo run" (`POST /api/workflows/demo/start`) returns
  `approval_path` for its `approval` wait, so the page can be tried without mail.

## My approvals (inbox)

`/admin/workflows/inbox` ("My approvals" in the menu, shown to every signed-in
user) lists the open waits of `waiting` runs that the viewer may answer, newest
first, 25 per page, each with a note box and Approve/Reject. The answer goes to
`POST /api/workflows/inbox/{run_id}/{name}/resume`.

- A wait bound to a user or role is listed for, and answerable by, that user
  or a holder of that role; one bound to both needs both.
- A wait bound to nobody is listed and answerable only with `workflows.resume`.
- A start-time claim the run has not reached yet (still unbound, before its
  `run.token` or wait) is left out and answered `not_found`, so it is not
  spent before the run binds it. Bound tokens can be answered before the run
  parks: the engine buffers the answer (`pending`).
- Every refusal of an answer (wrong actor, closed or unknown wait, another
  tenant's) answers `not_found`; a malformed body (non-boolean `approved`, a
  note over 2000 characters) is a 422.

## Notifications

Install the optional extra `simple_module_workflows[notifications]` (or mount
`simple_module_notifications` alongside `simple_module_workflows`) to enable
automatic workflow notifications. When `simple_module_notifications` is not
installed, notification calls are skipped silently; runtime delivery errors
are logged and swallowed without affecting workflow execution.

| Kind | Recipients | Link | Deduplication |
| --- | --- | --- | --- |
| `workflows.approval_requested` | Assigned `user_id` and/or eligible holders of `role` (both required when both are set; active, non-disabled, tenant-scoped in multi-tenant mode, paginated in batches of 500) | `/admin/workflows/inbox` | Per wait occurrence (`run_id`, `wait_name`, `wait_id`); replaying a wait notifies again |
| `workflows.run_failed` | Run `initiator_user_id` (skipped for system-started runs) | `/admin/workflows/{run_id}` only when the initiator holds `workflows.view`, otherwise none | Per `(run_id, fence)`; retrying and failing again notifies again |

Failure notifications include only the workflow name, step name, and safe error
code — never raw exception messages — so internal details remain behind the
`workflows.view` admin page. Expired, already-answered, or unbound waits do not
trigger approval notifications.

## Definitions

`/admin/workflows/definitions` (needs `workflows.view`) lists each registered
definition with its version, earlier versions, input model, the tenant's run
counts per status, stuck runs and the last failure, with "View runs" linking to
the runs list filtered by name. Names that have runs but no registered
definition appear under "Not registered".

## Admin console

`/admin/workflows` lists runs (filter by status, name, or `stuck`, 25 per
page) and shows one run with its steps, error and waits (token metadata only).
The run page reloads itself every 2 s while the run is `pending` or `running`,
or a delivered answer awaits its wait step. A `waiting` run is checked every
15 s, so an answer given elsewhere (another tab, the emailed link) shows up
without a manual reload. A `sleeping` run that wakes within
10 minutes is checked at its `wake_at` and then every 5 s until the sweep wakes
it; a longer sleep, a `stuck` run, a finished or cancelled run and a hidden tab
are not polled. The actions
(`/api/workflows`, all CSRF-checked and re-checking their permission):

| Action | Permission | Effect |
| --- | --- | --- |
| Cancel | `workflows.manage` | An active run becomes `cancelled`, its unconsumed tokens are closed. An advance in flight gives up at its next write |
| Retry | `workflows.manage` | A `failed` run goes back to `pending`; completed steps replay, the failed one runs again |
| Replay from step | `workflows.manage` | Forget the steps from a recorded `seq` on and run the tail again (any run not being advanced and not cancelled: a cancel is final) |
| Resume a wait | `workflows.resume` | Deliver an approve / reject payload `{approved, note}` to a waiting step, honouring its actor binding |
| Start demo run | `workflows.manage` | Only offered when the host registers `demo.approval` |

Replay from a step drops tokens recorded in the tail (replay mints new ones)
and re-opens a tail wait's earlier token unconsumed with a fresh 3-day TTL.
Resume answers every refusal as `not_found`; the admin form delivers
`{approved, note}`, so the waiting definition's model must accept that shape.

## Permissions

| Permission | Default roles | Allows |
| --- | --- | --- |
| `workflows.view` | admin, editor | The runs list and run detail |
| `workflows.manage` | admin | Cancel, retry, replay, start the demo |
| `workflows.resume` | admin | Resume a waiting human step |

## Database

The engine commits after every recorded step, so a run makes many short
transactions. On **SQLite** (the default dev database) there is a single
writer lock with a 5000 ms `busy_timeout`: per-step commits contend with HTTP
writes, so use it for low throughput only. Use **Postgres** for production
volume (the module's tests run on both).

## Security

- Tokens are derived, not random: `urlsafe_b64(HMAC-SHA256(key, run_id|name|nonce))`
  where `key = derive_key(root secret, label)` and the nonce is stored per
  token. Only the nonce and `sha256(raw)` are stored, so a database leak alone
  yields no usable token, and the raw string is never shown in the admin UI.
- Tokens are single-use, have a TTL (default 3 days, at most 30), and are
  bound to a run, a wait name and a tenant; optionally also to a user id
  and/or a role. A bound token resumes only for that principal.
- A claim pre-created at start takes the binding `run.token` later asks for
  when it is unbound and unanswered; a conflicting or already answered claim
  fails the run rather than accept an answer from the wrong actor.
  It also takes `run.token`'s `ttl` when that expires sooner.
- The implicit token of a `wait_for` with no `timeout` never expires: it has no
  raw string (only `resume_by_name` reaches it), so the 30-day bearer cap does
  not apply. The admin run page shows such a wait as "No deadline".
- A payload the wait's model rejects is not fatal: the engine reopens the
  token, keeps the wait `waiting`, records `rejected` (the validation errors,
  at most 500 characters, never the payload) in the wait step's output, and
  logs a warning with the run id and wait name. Resume again with a valid one.
- Resume collapses every failure (unknown, expired, consumed, other tenant,
  wrong actor, finished run) into `NotFound`, so it is no oracle.
  `resume_by_name` has no raw token and therefore always needs a principal.
- Every step, sweep and advance runs under the run's own tenant.
- **Limitation: rotating the root secret changes the raw string a replayed
  `token()` step returns** (the HMAC key changed, the nonce did not).
  Already-issued tokens keep working, since lookup is by the stored hash, but a
  link re-sent by a replay carries a new string. Re-issue links after a
  rotation if a run replays a `token()` call.
