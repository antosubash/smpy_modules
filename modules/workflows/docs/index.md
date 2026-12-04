# Workflows

`simple_module_workflows` runs durable, replayable async workflows on the
database and the Celery workers a host already has. A workflow is one `async`
function that may span hours or days: each `run.step(...)` is persisted,
`run.sleep(...)` and `run.wait_for(...)` cost nothing while idle, and a run
survives restarts and deploys. There is no new infrastructure.

- [Authoring](authoring.md): the decorator, `Run`, starting and resuming, versioning.
- [Operations](operations.md): worker, sweep, admin console, permissions, security.
- [Testing](testing.md): `WorkflowTestRunner`, `fake_workflows`, the clock.

## Concepts

- **Definition**: an `async def fn(run, data: Model)` registered with
  `@workflow(name, version=n)`. The `data` annotation is a Pydantic model and
  is the run's input schema.
- **Run**: one execution of a definition, a row in `workflows_run`.
- **Call**: every `run.step`, `run.sleep`, `run.token` and `run.wait_for` is
  recorded as a row in `workflows_step`, numbered by `seq` in call order.
- **Replay**: the engine never keeps a workflow in memory between advances. To
  continue a run it calls the function again from the top; each call whose
  row is already recorded returns the recorded result instead of running, and
  the first unrecorded call executes for real. So the function must be
  deterministic between calls (see [authoring](authoring.md#replay-rules)).
- **Advance**: one pass of that replay, run by the Celery task
  `workflows.advance` under a lease and a fence. It ends when the function
  returns, fails, or suspends (sleeping, waiting, backing off a failed step).
- **Token**: a single-use, hashed secret that lets a human or another system
  deliver a payload to a named `wait_for` ([security](operations.md#security)).

## Run statuses

| Status | Meaning |
| --- | --- |
| `pending` | Inserted, first advance not yet started |
| `running` | An advance holds it (heartbeat updated per step) |
| `sleeping` | Parked until `wake_at`: a `run.sleep`, or a failed step backing off |
| `waiting` | Parked on a `run.wait_for`, until a payload arrives or `wake_at` (the timeout) |
| `completed` | The function returned; `output` holds its JSON result |
| `failed` | Dead-lettered; `error = {code, step, message}` |
| `cancelled` | Cancelled by an operator; `error.code = "cancelled"` |

`pending`, `running`, `sleeping` and `waiting` are active; the rest are
terminal. Error codes of a `failed` run: `step_failed` (a step raised past its
retries, returned a non-JSON value, or the function raised),
`replay_mismatch`, `version_mismatch`, `definition_missing`, `stuck`.

Step kinds are `step`, `sleep`, `wait` and `token`; a step row is `completed`,
`failed` or, for a wait not yet settled, `waiting`.

## Tables

All three are tenant-scoped (`tenant_id`), created by the host migration.

| Table | One row per | Notable columns |
| --- | --- | --- |
| `workflows_run` | run | `name`, `version`, `status`, `input`, `output`, `error` (JSON), `start_key`, `initiator_user_id`, `correlation_id`, `wake_at`, `fence`, `attempts`, `heartbeat_at`, `finished_at` |
| `workflows_step` | recorded call | `run_id`, `seq`, `name`, `kind`, `status`, `output` (JSON), `error`, `attempts`; unique on `(tenant, run, seq)` and `(tenant, run, name)` |
| `workflows_token` | token | `run_id`, `name`, `token_hash`, `nonce`, bound `user_id` / `role`, `expires_at`, `consumed_at`, `payload` (JSON); unique on `(tenant, hash)` and `(tenant, run, name)` |

`uq_workflows_run_active_start_key` is a partial unique index: one active run
per `(tenant, name, start_key)`, which makes `start_workflow(key=...)`
idempotent.

## Where things live

| Path | Contents |
| --- | --- |
| `sm_workflows.contracts` | The only import path other modules use: `workflow`, `Run`, `start_workflow`, `resume`, `resume_by_name`, `cancel`, result types, `WaitTimeout` |
| `sm_workflows.api` | `start_workflow`, `resume`, `resume_by_name`, `cancel`, `retry`, `replay_from` (never commit) |
| `sm_workflows.engine` | `advance_run`, the sweep, tokens, waits |
| `sm_workflows.testing` | Test runner, fake, pytest plugin |

The module has no `depends_on`: it needs only the framework and
`background_tasks`. Other modules start workflows through `sm_workflows.contracts`.
