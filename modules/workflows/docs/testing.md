# Testing workflows

`sm_workflows.testing` ships helpers, loaded by the `sm_workflows` pytest
plugin (a `pytest11` entry point) in any suite that installs
`simple_module_workflows`. They need the `clock` fixture from
`simple_module_test`.

## Running real workflows: `workflow_runner`

`workflow_runner(app_or_session_factory, tenant=None)` returns a
`WorkflowTestRunner` and closes it after the test. While it is open, every
advance the engine would send to Celery goes to the runner's own queue, and
nothing really sleeps: moving the clock is how a sleep or a wait timeout passes.

```python
async def test_approval(workflow_runner, app, clock):
    runner = workflow_runner(app)
    run_id = await runner.start("expenses.approval", {"user_id": "u1"}, claims=["manager"])
    assert await runner.run_until_idle() == RunStatus.WAITING

    token = runner.last_started.tokens["manager"]
    await runner.resume(token, {"approved": True})
    assert await runner.run_until_idle() == RunStatus.COMPLETED
    assert (await runner.get()).output == {"approved": True}
```

| Method | Does |
| --- | --- |
| `start(name, input=None, **kw)` | `start_workflow` in its own committed session; `kw` is `key`, `claims`, `initiator_user_id`; returns the run id and keeps `last_started` |
| `run_until_idle(run_id=None, max_rounds=50)` | Advance every queued run and sweep, until nothing is left; returns the run's `RunStatus`; raises `RunNotIdle` after `max_rounds` |
| `advance(run_id=None, **delta)` | Move the clock by `timedelta(**delta)` (`days=3`), then `run_until_idle` |
| `resume(token, payload, principal=None)` | `resume` in its own committed session; the advance it queues runs on the next `run_until_idle` |
| `get`, `status`, `steps` | The run row (`output`, `error`, `wake_at`), its `RunStatus`, and its recorded calls in `seq` order |

`run_id` defaults to the last run started. Runs use the tenant bound at call
time, else `tenant`, else `default`. Definitions must be imported (or
discoverable) in the test process; use `_reset_registry()` from
`sm_workflows.contracts` to isolate tests that register their own.

Use a Postgres run (`SM_TEST_DATABASE_URL`) to exercise row locking; the
default SQLite database covers the logic.

## Testing code that starts workflows: `fake_workflows`

For a module that only *starts* a workflow, and should not need the tables,
a worker or the definition, the `fake_workflows` fixture replaces
`start_workflow`:

```python
async def test_import_kicks_off_review(client, fake_workflows):
    await client.post("/api/things/1/submit")
    fake_workflows.assert_started("things.review", input={"thing_id": "1"}, count=1)
```

Every start is recorded in `fake_workflows.started` (`StartedCall`: `name`,
`input`, `key`, `claims`, `initiator_user_id`, `run_id`); nothing is inserted
or sent. A repeated `key` returns the first run with `created=False`, and
claimed tokens come back as `fake-token:<run_id>:<claim>`. Helpers:
`calls(name=None)`, `assert_started(name, input=None, count=None)`,
`assert_not_started(name=None)`.
