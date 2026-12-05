# simple_module_workflows

Durable, replayable async workflows for [SimpleModule](https://github.com/antosubash/simple_module_python)
hosts. A workflow is one `async` function that can span hours or days: each
`run.step(...)` is persisted, `run.sleep(...)` and `run.wait_for(...)` cost
nothing while idle, and the run survives restarts. It runs on the database and
the Celery workers the host already has (no Temporal, no new infrastructure).

## Install

```bash
pip install simple_module_workflows
```

The host discovers the module through its `simple_module` entry point. Generate
the host migration (`make migration msg="add workflows"`), apply it, and start a
worker that serves the `workflows` queue.

## Usage

```python
from datetime import timedelta

from pydantic import BaseModel
from sm_workflows.contracts import Run, WaitTimeout, approval_path, workflow


class Input(BaseModel):
    user_id: str


class Decision(BaseModel):
    approved: bool
    note: str = ""


@workflow("expenses.approval", version=1)
async def approval(run: Run, data: Input) -> dict:
    report = await run.step("load", lambda: load_report(data.user_id))
    token = await run.token("manager", ttl=timedelta(days=3), role="manager")
    await run.step("notify", lambda: send_mail(link=approval_path(token)))
    try:
        decision = await run.wait_for("manager", model=Decision, timeout=timedelta(days=3))
    except WaitTimeout:
        return {"status": "expired"}
    return {"approved": decision.approved}
```

List the module that defines workflows under the entry-point group
`simple_module_workflows.definitions` so the web app and every worker load it.

Steps return JSON-able values only (Pydantic models, primitives, lists and
dicts of them); state is never pickled.

## Permissions

| Permission | Default roles | Allows |
| --- | --- | --- |
| `workflows.view` | admin, editor | The runs list and run detail |
| `workflows.manage` | admin | Cancel, retry and replay from a step |
| `workflows.resume` | admin | Approve or reject a waiting human step |

## Routes

- `/admin/workflows`: the admin console (runs list and run detail).
- `/api/workflows`: the admin JSON actions.

## Documentation

- [Overview and concepts](docs/index.md): statuses, tables, replay.
- [Authoring](docs/authoring.md): the decorator, `Run`, starting and resuming, versioning.
- [Operations](docs/operations.md): worker, sweep, admin console, security.
- [Testing](docs/testing.md): `WorkflowTestRunner` and `fake_workflows`.
