# workflows module — design (issue #515)

## Goal & scope

A new distributable module, `modules/workflows` (`simple_module_workflows`, package
`sm_workflows`). It lets any module write a multi-step process that spans hours or days
as one `async` function. The process survives restarts, and its sleeps and human or
webhook waits cost nothing while idle. It runs on the database and Celery workers the
repo already has. There's no Temporal and no new infrastructure.

**In:** the engine (step persistence and replay, durable sleep, wait/resume tokens, early
claims), three tables plus a migration, Celery advance tasks plus a beat sweep
(watchdog), the admin UI (runs list, run detail, cancel/retry/replay-from-step, an
approve/reject form for human waits), a deterministic test runner plus
`fake_workflows`, a host demo workflow, and docs. The framework bump to 0.0.52 is
included because `clock`, `sm_context`, `captured_tasks` and the lease API live there.

**Out:** a visual workflow designer, workflows defined at runtime or in the database
(code only), parallel fan-out/`gather` of steps inside one run (later), child
workflows, a `WorkflowRunner` protocol in `simple_module_core` (the issue defers it),
Prometheus metrics (status counts on the admin page and structured logs only), and
moving existing modules (newsletter, events, images) onto workflows.

## Approach

**Replay-from-top deterministic engine.** Each advance re-runs the workflow function
from the start. `run.step(name, fn)` returns the stored result when that step is already
recorded; otherwise it executes `fn`, stores the output, and the run continues. `sleep`
and `wait_for` suspend the run by raising an internal `Suspend` exception that the engine
catches. This is the Laravel / Durable-Functions model the issue asks for.

Rejected alternatives:
- *Explicit state machine (steps as a declared list):* this is simpler to replay, but it
  loses the single-async-function programming model, which is the point of the issue.
- *A Celery chain or canvas per step:* not durable across long sleeps, and a sweep can't
  recover lost messages.

## Design

### Programming model (`sm_workflows.contracts`)

```python
from sm_workflows.contracts import workflow, Run, start_workflow, resume, WaitTimeout

class Input(BaseModel): user_id: str
class Decision(BaseModel): approved: bool; note: str = ""

@workflow("expenses.approval", version=1)
async def approval(run: Run, data: Input) -> dict:
    report = await run.step("load", lambda: load_report(data.user_id))   # sync or async fn
    token = await run.token("manager", ttl=timedelta(days=3), role="manager")
    await run.step("notify", lambda: send_mail(link=f"/approve?t={token}"))
    try:
        d = await run.wait_for("manager", model=Decision, timeout=timedelta(days=3))
    except WaitTimeout:
        return {"status": "expired"}
    await run.sleep("cool-off", timedelta(hours=1))
    return {"approved": d.approved}
```

- `run.step(name, fn, *, retries=3, backoff=timedelta(seconds=30))` runs at most once
  per successful completion (at-least-once if the worker crashes between `fn` and the
  commit, which is documented). The output is serialized with `TypeAdapter` to JSON.
  Return values must be JSON-able (Pydantic models, primitives, dicts and lists of
  them). Anything else, pickle included, is rejected at store time.
- `run.sleep(name, delta)` stores `wake_at = utcnow() + delta`, sets the run to
  `sleeping`, and frees the worker.
- `run.token(name, *, ttl, user_id=None, role=None) -> str` creates a resume token
  bound to `(run_id, wait name, tenant_id, actor)`. It's replay-safe: on later advances
  it returns the same raw string (see Tokens).
- `run.wait_for(name, *, model, timeout=None) -> model` returns the delivered payload
  validated by `model`. Without a delivered payload, the run sets `waiting` (with
  `wake_at` = timeout) and suspends. After the timeout it raises `WaitTimeout`, which
  the workflow can catch.
- `run.id`, `run.tenant_id`, `run.initiator_user_id` and `run.now()` (`utcnow()`,
  deterministic per advance via the recorded step).
- Steps, sleeps, waits and tokens all take an explicit `name`. A name is unique per run.

### Starting and resuming

- `await start_workflow(db, "expenses.approval", Input(...), *, key=None, claims=()) ->
  Started(run_id, tokens={claim: raw})`. It inserts the run as `pending` and enqueues
  an advance after commit. It never commits itself: it joins the caller's transaction.
  `key` is an idempotent start: unique on `(tenant_id, name, start_key)` among runs that
  are still active, so a second start returns the existing run. `claims` pre-creates
  tokens so that a webhook arriving before the run reaches `wait_for` is buffered.
- `await resume(db, raw_token, payload, *, principal=None) -> Delivered | Pending |
  NotFound`. One atomic `UPDATE … SET consumed_at=now, payload=… WHERE token_hash=… AND
  tenant_id=… AND consumed_at IS NULL AND expires_at > now`.
  - `Delivered`: the run is waiting on this name, and an advance is enqueued after
    commit.
  - `Pending`: the payload is buffered because the run hasn't reached `wait_for` yet.
  - `NotFound`: the token is unknown, expired, already consumed, belongs to another
    tenant, or the actor doesn't match. These all collapse to one result, so the
    response doesn't reveal which. It joins the caller's transaction.
- `await cancel(db, run_id)` and `resume_by_name(db, run_id, wait_name, payload,
  principal)` (for the admin approve form).

### Registry and discovery

The `@workflow` decorator registers into a process-wide registry. Modules list their
definition modules under the entry-point group `simple_module_workflows.definitions`.
The app and workers both load that group (workers never build the app; this is the same
pattern as `sm_search.contracts.registry`). The host demo is a small installable
`host_demo` path entry, or it registers at host import. The plan picks whichever the
host's uv setup allows.

### Data model (one migration with `branch_labels=("workflows",)`; all `MultiTenantMixin`)

| table | columns (essentials) | uniques (all include `tenant_id`, SM024) |
|---|---|---|
| `workflows_run` | id (uuid str), name, version, status, input json, output json, error, start_key, initiator_user_id, correlation_id, wake_at, fence int, attempts, heartbeat_at, created/updated/finished_at | partial unique `(tenant_id, name, start_key) WHERE start_key IS NOT NULL AND status IN active` (`sqlite_where` + `postgresql_where`) |
| `workflows_step` | id, run_id FK, seq, name, kind (step/sleep/wait/token), status, output json, error, attempts, started_at, finished_at | `(tenant_id, run_id, seq)`, `(tenant_id, run_id, name)` |
| `workflows_token` | id, run_id FK, name, token_hash, nonce, user_id, role, expires_at, consumed_at, payload json, created_at | `(tenant_id, token_hash)`, `(tenant_id, run_id, name)` |

Statuses: `pending, running, sleeping, waiting, completed, failed, cancelled`. `failed`
is the dead letter and carries `error.code` (`step_failed`, `replay_mismatch`,
`version_mismatch`, `stuck`, `definition_missing`). Indexes go on `(status, wake_at)` for
the sweep.

### Execution

- Celery task `workflows.advance(run_id)` on queue `workflows`, sent with
  `enqueue_after_commit` and stamped with the tenant header. Short sleeps (≤ 1 h) are also
  sent with `countdown`. Longer ones rely only on the sweep, which avoids Redis
  visibility-timeout redelivery.
- The advance takes `lease(f"workflows:run:{id}", ttl, blocking=False)`; if it's busy
  it returns. The lease `fence` is written to `run.fence`, and every step or status
  write is `WHERE fence = :fence`, so a stale holder (one whose lease expired mid-step)
  can't overwrite. The run executes strictly inside `tenant_context(run.tenant_id)`,
  with `sm_context` carrying `workflow_run_id` and `workflow` plus the run's stored
  `correlation_id`. Those reach logs and Sentry.
- Each step is committed in its own transaction, so SQLite's single writer is held only
  briefly.
- **Versioning and replay mismatch:** a run stores `version`. If the registered
  definition's version differs from the run's version, the run fails with
  `version_mismatch`. A definition may keep `previous_versions={1: old_fn}` to finish
  in-flight runs. During replay, if the n-th call's name or kind differs from the stored
  step `seq=n`, the run fails with `replay_mismatch`. It never loops and never writes
  partial state.
- **Sweep** `workflows.sweep` (beat every 30 s, `expires` 25 s; also a framework
  `ScheduledJob`, so it works with `SM_IN_PROCESS_SCHEDULER` and no beat) goes tenant by
  tenant under `tenant_context` and enqueues advances for:
  - `sleeping`/`waiting` runs whose `wake_at <= now`;
  - `pending` runs older than 60 s (a lost send);
  - `running` runs whose `heartbeat_at` is older than `stuck_after` (default 15 min).
    It re-advances them up to `max_attempts` (5), then fails them with `stuck`.
- Without a worker and with eager mode on, advances run inline. The code doesn't rely on
  that.

### Admin UI (Inertia, `/admin/workflows`)

- **Runs list:** status counts (the "metrics": active, waiting, sleeping, failed, stuck),
  filters (status, name), and a table (name, status, started, updated, initiator).
- **Run detail:** input/output/error JSON, the step timeline (seq, name, kind, status,
  attempts, duration, output preview), and waits (name, bound actor, expires,
  consumed). Only token metadata is shown, never the raw token or its hash.
  - Actions: **Cancel** (active runs) and **Retry** (failed runs: reset to `pending`,
    attempts 0, advance; completed steps replay from storage).
  - **Replay from step N** (deletes steps with seq ≥ N and re-advances; confirmation
    dialog).
  - **Approve/Reject form** for a waiting human wait, shown only when the viewer matches
    the bound user or role and holds `workflows.resume`.
- Permissions: `workflows.view`, `workflows.manage` (cancel/retry/replay) and
  `workflows.resume`. Mutations need CSRF and re-check permission plus actor binding on
  the server.
- en/de locales, `i18n_audience="admin"`.

### Security

- Tokens: `nonce = secrets.token_urlsafe(32)` is stored. `raw = urlsafe_b64(HMAC(
  derive_key(SM secret, b"simple-module/v1/workflows/resume-token"), run_id|name|nonce))`
  and `token_hash = sha256(raw)` is stored. A database leak alone doesn't yield usable
  tokens, and a replay can recompute the raw token. The tokens are single-use (atomic
  conditional update), have a short TTL (default 3 days, max 30 days), and are bound to
  run, wait, tenant and actor.
- Every run stores `tenant_id` and `initiator_user_id`. Steps run under
  `tenant_context(tid)` and never under `all_tenants()`; only the sweep's tenant
  enumeration does.
- JSON/Pydantic only. A repo test asserts that no `pickle`, `eval` or `exec` appears in
  `sm_workflows`.

## Decisions made (override any at approval)

1. **The framework bump to 0.0.52 goes in this PR** (the host pins `==0.0.51`, and the
   needed `clock`, `sm_context`, `captured_tasks` and leases first ship in 0.0.52). It
   isn't a separate PR, because nothing else needs it and merging is gated.
2. Package `sm_workflows`, dist `simple_module_workflows`, queue `workflows`, route
   prefixes `/api/workflows` and `/admin/workflows`.
3. Definitions are registered by decorator plus the entry-point group
   `simple_module_workflows.definitions`.
4. Step names are explicit and required, including for `sleep`, `wait_for` and `token`.
5. Sleeps over 1 h are woken only by the sweep (30 s granularity); shorter ones also
   get a Celery `countdown`.
6. Default retry is 3 attempts with exponential backoff from 30 s. The stuck threshold
   is 15 min and stuck runs get 5 re-advances.
7. `resume` collapses every failure to `NotFound`, so it can't be used as an oracle.
8. Host demo workflow `demo.approval`: a step, a 1 min sleep, an admin-role approval
   wait, then completion. A "Start demo run" button appears in the admin when the host
   registers it, and it's used for QA and e2e.
9. SQLite is documented as low-throughput only (single-writer lock with
   `busy_timeout=5000`); Postgres is recommended for production volume.

## Testing

- **Unit/integration (SQLite plus the Postgres CI "core" bucket via
  `scripts/pytest_modules_pg.sh`):**
  - replay determinism; step retries and dead letter; `replay_mismatch` and
    `version_mismatch`;
  - sleep and timeout with the `clock` fixture (zero real sleeps);
  - token single-use under concurrent `resume` (two sessions racing), early claim
    (`Pending`, then `Delivered` on arrival), and cross-tenant and wrong-actor
    `NotFound`;
  - fence rejection of a stale holder, idempotent start key, the sweep's
    stuck/lost/wake paths, cancel/retry/replay-from-step, and an SM024 doctor check;
  - the no-pickle/eval guard.
- **Test helpers shipped in `sm_workflows.testing`:** `WorkflowTestRunner(app or
  session_factory, clock)`, which offers `.start()`, `.run_until_idle()`,
  `.advance(days=…)` (moves the clock and runs the sweep) and `.resume()`; and the
  `fake_workflows` fixture with `assert_started(name, input=…)`.
- **Frontend:** vitest for the list and detail pages.
- **E2E (Playwright):** start the demo run from the admin, see it `waiting`, approve
  it, see it `completed` with the step timeline. Browser QA exercises cancel, retry and
  replay on the demo.

## Risks

- **0.0.52 bump fallout** (deprecated import paths, behavior changes) could break other
  modules. Mitigation: run the whole suite after the bump commit and fix what breaks in
  the same PR. If the breakage is large, it splits into its own PR first.
- **The partial unique index on SQLite and Postgres through Alembic autogenerate** may
  need a hand-written migration.
- **Lease backend selection in tests** (in-process backend, process-global): the test
  runner configures it explicitly.
- **Size:** this is an L. Expect around 25 to 35 files in the module.
