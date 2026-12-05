"""The demo workflow this host registers: ``demo.approval``.

The workflows console offers "Start demo run" only when a definition named
``demo.approval`` is registered; this is it. It prepares, pauses, then waits
for an admin to approve or reject it on the run's page:

1. step ``prepare`` returns ``{"prepared": true}``;
2. sleep ``pause`` for ``SM_WORKFLOWS_DEMO_SLEEP_SECONDS`` (default 60; the e2e
   host sets 0 so the run reaches its wait in the request that starts it);
3. token ``approval``, bound to the ``admin`` role, valid for 3 days;
4. step ``notify``: tells the user who started the run (an in-app notification
   of kind ``demo.approval_requested`` linking to the run's page; a run with no
   initiator notifies nobody);
5. wait ``approval`` for a :class:`DemoDecision`, up to 3 days;

and returns the decision. This is version 2 (the ``notify`` step is new); version 1 is kept
for runs already waiting. A host defines its own workflows the same way and
imports them at startup; a distributable module lists them under the
``simple_module_workflows.definitions`` entry-point group instead. This host is
not a package (``package = false``), so it has no entry points: ``main.py`` and
``worker.py`` import this module for its side effect, the registration, which
includes the notification kind: kinds are registered at import time, never in
``on_startup``, because a Celery worker only knows the kinds its imports run.

``SM_WORKFLOWS_DEMO_SLEEP_SECONDS`` is read from the process environment (export
it, or set it in the e2e host's environment); the root ``.env`` is read by the
settings classes, not into ``os.environ``. It is read when the sleep is first
reached, and a replay keeps the wake time recorded then.
"""

from __future__ import annotations

import os
from datetime import timedelta
from typing import Any, Final
from urllib.parse import quote

from pydantic import BaseModel
from sm_notifications.contracts import NotificationKind, notify, register_kind
from sm_notifications.core.tenancy import tenant_scope
from sm_notifications.core.worker import worker_session_factory
from sm_workflows.contracts import Run, workflow
from sm_workflows.core.constants import ADMIN_VIEW_PREFIX

DEMO_WORKFLOW: Final = "demo.approval"
SLEEP_ENV: Final = "SM_WORKFLOWS_DEMO_SLEEP_SECONDS"
DEFAULT_SLEEP_SECONDS: Final = 60
APPROVAL: Final = "approval"
APPROVER_ROLE: Final = "admin"
APPROVAL_TTL: Final = timedelta(days=3)
NOTIFY_STEP: Final = "notify"
NOTIFICATION_KIND: Final = "demo.approval_requested"

register_kind(NotificationKind(key=NOTIFICATION_KIND, label_key="Demo approval requests"))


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


async def _notify_initiator(run: Run) -> dict[str, bool]:
    """Notify who started the run, with a link to its page; once per run."""
    user_id = run.initiator_user_id
    if user_id is None:
        return {"notified": False}
    # A step has no request session: open one on the worker's database, in the
    # run's tenant, and commit it here (``notify`` never does).
    with tenant_scope(run.tenant_id):
        async with worker_session_factory()() as db:
            created = await notify(
                db,
                recipients=[user_id],
                kind=NOTIFICATION_KIND,
                title="Demo approval requested",
                body="The demo run is waiting for an approval.",
                link=f"{ADMIN_VIEW_PREFIX}/{quote(run.id, safe='')}",
                dedupe_key=f"{DEMO_WORKFLOW}:{run.id}",
            )
            await db.commit()
    return {"notified": bool(created)}


async def _demo_approval_v1(run: Run, data: DemoInput) -> dict[str, Any]:
    """Version 1, without the ``notify`` step: finishes runs already waiting on it
    (a changed call sequence is a ``replay_mismatch`` for those)."""
    del data
    await run.step("prepare", _prepare)
    await run.sleep("pause", timedelta(seconds=sleep_seconds()))
    await run.token(APPROVAL, ttl=APPROVAL_TTL, role=APPROVER_ROLE)
    decision = await run.wait_for(APPROVAL, model=DemoDecision, timeout=APPROVAL_TTL)
    return {"approved": decision.approved, "note": decision.note}


@workflow(DEMO_WORKFLOW, version=2, previous_versions={1: _demo_approval_v1})
async def demo_approval(run: Run, data: DemoInput) -> dict[str, Any]:
    del data
    await run.step("prepare", _prepare)
    await run.sleep("pause", timedelta(seconds=sleep_seconds()))
    await run.token(APPROVAL, ttl=APPROVAL_TTL, role=APPROVER_ROLE)
    await run.step(NOTIFY_STEP, lambda: _notify_initiator(run))
    decision = await run.wait_for(APPROVAL, model=DemoDecision, timeout=APPROVAL_TTL)
    return {"approved": decision.approved, "note": decision.note}
