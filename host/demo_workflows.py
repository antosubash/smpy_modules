"""The demo workflow this host registers: ``demo.approval``.

The workflows console offers "Start demo run" only when a definition named
``demo.approval`` is registered; this is it. It prepares, pauses, then waits
for an admin to approve or reject it on the run's page:

1. step ``prepare`` returns ``{"prepared": true}``;
2. sleep ``pause`` for ``SM_WORKFLOWS_DEMO_SLEEP_SECONDS`` (default 60; the e2e
   host sets 0 so the run reaches its wait in the request that starts it);
3. token ``approval``, bound to the ``admin`` role, valid for 3 days;
4. wait ``approval`` for a :class:`DemoDecision`, up to 3 days;

and returns the decision. A host defines its own workflows the same way and
imports them at startup; a distributable module lists them under the
``simple_module_workflows.definitions`` entry-point group instead. This host is
not a package (``package = false``), so it has no entry points: ``main.py`` and
``worker.py`` import this module for its side effect, the registration.

``SM_WORKFLOWS_DEMO_SLEEP_SECONDS`` is read from the process environment (export
it, or set it in the e2e host's environment); the root ``.env`` is read by the
settings classes, not into ``os.environ``. It is read when the sleep is first
reached, and a replay keeps the wake time recorded then.
"""

from __future__ import annotations

import os
from datetime import timedelta
from typing import Any, Final

from pydantic import BaseModel
from sm_workflows.contracts import Run, workflow

DEMO_WORKFLOW: Final = "demo.approval"
SLEEP_ENV: Final = "SM_WORKFLOWS_DEMO_SLEEP_SECONDS"
DEFAULT_SLEEP_SECONDS: Final = 60
APPROVAL: Final = "approval"
APPROVER_ROLE: Final = "admin"
APPROVAL_TTL: Final = timedelta(days=3)


class DemoInput(BaseModel):
    """The demo takes no input; the console starts it with ``{}``."""


class DemoDecision(BaseModel):
    approved: bool
    note: str = ""


def sleep_seconds() -> int:
    """The configured pause, in whole seconds; a bad or negative value is the default."""
    raw = os.environ.get(SLEEP_ENV, "").strip()
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_SLEEP_SECONDS
    return value if value >= 0 else DEFAULT_SLEEP_SECONDS


def _prepare() -> dict[str, bool]:
    return {"prepared": True}


@workflow(DEMO_WORKFLOW, version=1)
async def demo_approval(run: Run, data: DemoInput) -> dict[str, Any]:
    del data
    await run.step("prepare", _prepare)
    await run.sleep("pause", timedelta(seconds=sleep_seconds()))
    await run.token(APPROVAL, ttl=APPROVAL_TTL, role=APPROVER_ROLE)
    decision = await run.wait_for(APPROVAL, model=DemoDecision, timeout=APPROVAL_TTL)
    return {"approved": decision.approved, "note": decision.note}
