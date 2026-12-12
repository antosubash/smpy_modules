# Authoring workflows

## Defining

```python
from datetime import timedelta
from pydantic import BaseModel
from sm_workflows.contracts import Run, WaitTimeout, approval_path, workflow


class Input(BaseModel):
    user_id: str


class Decision(BaseModel):
    approved: bool


@workflow("expenses.approval", version=1)
async def approval(run: Run, data: Input) -> dict:
    report = await run.step("load", lambda: load_report(data.user_id))
    token = await run.token("manager", ttl=timedelta(days=3), role="manager")
    await run.step("notify", lambda: send_mail(report, link=approval_path(token)))
    try:
        decision = await run.wait_for("manager", model=Decision, timeout=timedelta(days=3))
    except WaitTimeout:
        return {"status": "expired"}
    await run.sleep("cool-off", timedelta(hours=1))
    return {"approved": decision.approved}
```

- The name must match `^[a-z][a-z0-9_.-]{1,62}[a-z0-9]$` (3 to 64 characters).
  `version` is an integer of at least 1. Registering a second, different
  function under one name raises `ValueError`.
- The function takes `(run, data)`; `data`'s annotation must be a Pydantic
  `BaseModel` subclass. The start validates the input against it and stores
  `data` as JSON.
- Whatever the function returns is stored as the run's `output`, and must be
  JSON-able.
- `approval_path(token)` is the console path of the approval page for a
  `token()`'s raw string (`/admin/workflows/approve?t=...`). Prefix the host's
  public origin to email it. The approver must be signed in, and the page shows
  the request only when the token's `user_id`/`role` binding allows them; see
  [operations](operations.md#approval-page). When `simple_module_notifications`
  is installed (`simple_module_workflows[notifications]`), parking a bound wait
  also sends an automatic `workflows.approval_requested` notification linking to
  `/admin/workflows/inbox` — separate from any explicit `notify` step or email a
  workflow author writes.

### Entry-point group

Definitions register when their module is imported. The web app and every
worker (workers never build the app) import the modules listed under the
entry-point group `simple_module_workflows.definitions`:

```toml
[project.entry-points."simple_module_workflows.definitions"]
my_module = "sm_mymodule.workflows"
```

`discover_definitions()` runs once per process (at app startup and in the
`workflows.advance` task); an entry point that fails to import is logged and
skipped. A run whose definition is not registered in the worker that advances
it fails with `definition_missing`.

## Run API

Every call takes an explicit `name`, **unique within the run** (a repeat raises
`WorkflowError`); replay matches the n-th call by name and kind.

| Call | Does |
| --- | --- |
| `await run.step(name, fn, retries=3, backoff=30s)` | Runs `fn` (sync or async) once and records its JSON result; on replay returns the record without calling `fn` |
| `await run.sleep(name, delta)` | Parks the run until `now + delta`; no worker is held |
| `await run.token(name, ttl=3d, user_id=None, role=None)` | Returns the raw resume token for the wait `name` (same string on replay) |
| `await run.wait_for(name, model=M, timeout=None)` | Returns the delivered payload validated as `M`; raises `WaitTimeout` after `timeout` |
| `run.now()` | The time this advance started; constant within one advance |
| `run.id`, `run.tenant_id`, `run.initiator_user_id` | Run identity |

A token call is recorded as a `token` step named `token:<name>` (so it does
not clash with the wait `<name>` it serves); the wait itself is recorded under
the bare `<name>`.

### Steps: at-least-once

A step's side effect runs, then its result is committed in a separate
transaction. A crash between the two re-runs the step on the next advance, so
**steps have at-least-once semantics: make them idempotent** (use an
idempotency key your downstream accepts, derived from `run.id` and the step name).

On an exception the failure is recorded and, while `attempt < retries`, the run
sleeps `backoff * 2 ** (attempt - 1)` and retries that step on the next
advance. After the last attempt the run fails with `step_failed`. `retries=1`
means no retry.

### Waits and tokens

`wait_for(name, ...)` parks the run as `waiting`. Delivery wins over timeout:
a payload consumed first is returned even if the deadline has passed, and one
arriving after the timeout finds the token expired. Without `run.token`, a
wait still gets an implicit token so an admin can resume it by name; it expires
at the wait's `timeout`, and with no `timeout` it never expires (its raw string
is never handed out, so the 30-day cap below does not apply). A `run.token` TTL
must be positive and at most 30 days (`ValueError` otherwise). To give a human
a link, call `run.token(name)` first and send it from a step.

A delivered payload that `model` rejects does not fail the run: the token is
reopened (same expiry and binding), the wait stays `waiting` with a short
`rejected` summary of the validation errors in its step output (never the
payload), a warning is logged, and a later valid resume completes the wait.

### JSON only

Step results, wait payloads, run input and output go through Pydantic's
`TypeAdapter`: models, datetimes, decimals, primitives and lists and dicts of
them serialize. Anything else raises `WorkflowError`, and a step returning
such a value fails `step_failed`. Nothing is pickled. A replayed step returns
the **JSON form** (a model comes back as a `dict`, a datetime as a string);
validate it yourself if you need the type.

## Starting and resuming

All of these take an `AsyncSession` and **never commit**: they join the
caller's transaction, and the first advance is enqueued after commit.

```python
from sm_workflows.contracts import start_workflow, resume, resume_by_name, cancel

started = await start_workflow(
    db,
    "expenses.approval",
    Input(user_id="u1"),
    key="report-42",
    claims=["manager"],
    initiator_user_id=user.id,
)
# Started(run_id, created, tokens)
```

- `key` makes the start idempotent: while a run with that key is active,
  starting again returns it with `created=False` and no tokens.
- `claims` pre-creates tokens (default TTL, no actor binding) so a payload that
  arrives before the run reaches `wait_for` is **buffered** (`Pending`). Their
  raw strings are in `Started.tokens`. If the workflow later asks for a binding
  with `run.token`, an unbound, unconsumed claim takes it; a claim already
  answered, or bound differently, fails the run (`step_failed`). A `run.token`
  `ttl` shorter than the claim's remaining TTL tightens the claim's expiry (the
  earlier of the two wins).
- `resume(db, raw_token, payload, principal=None)` returns `Delivered`
  (the run was waiting; an advance is enqueued), `Pending` (buffered), or
  `NotFound` (unknown, expired, consumed, another tenant's, wrong actor, run
  finished: one answer for all).
- `resume_by_name(db, run_id, name, payload, principal=...)` is the admin form;
  it needs a principal.
- `cancel(db, run_id)` returns `False` if the run is not active.
- `retry` and `replay_from` (in `sm_workflows.api`) are operator controls: retry
  re-runs a `failed` run's failed step; `replay_from(run_id, seq)` forgets the
  recorded steps from `seq` on and runs that tail again.

## Replay rules

The function body is re-executed from the top on every advance, so between
calls it must behave the same way each time:

- Do side effects, reads of the clock, randomness and I/O only inside
  `run.step`. Use `run.now()`, not `datetime.now()`.
- The sequence of calls (name and kind) must not change for an existing run. If
  the n-th call differs from the recorded row, the run fails with
  `replay_mismatch`.
- Do not catch `Exception` around a call to swallow engine control flow: the
  engine's suspend and failure signals derive from `BaseException` precisely so
  `except Exception` cannot hide them. Catching `WaitTimeout` is expected.

## Versioning

`version` is stored on each run. When you change a definition in a way that
alters its call sequence, bump `version` and keep the old function for runs
already in flight:

```python
@workflow("expenses.approval", version=2, previous_versions={1: approval_v1})
async def approval(run: Run, data: Input) -> dict: ...
```

A run started under version 1 finishes on `approval_v1` (with that function's
own input annotation); one with a version that is neither current nor in
`previous_versions` fails `version_mismatch`. `previous_versions` keys must be
older than `version`.
