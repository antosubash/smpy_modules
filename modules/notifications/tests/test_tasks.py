"""The Celery tasks, their light config and the beat entries."""

from __future__ import annotations

import subprocess
import sys
from typing import Any

from celery.schedules import crontab
from sm_notifications import task_config, tasks
from sm_notifications.core import worker
from sm_notifications.core.constants import QUEUE, TASK_DELIVER, TASK_DIGEST, TASK_PRUNE
from sm_notifications.delivery.send import DeliveryStats


def test_routes_on_the_queue():
    assert {QUEUE} == task_config.QUEUES
    assert task_config.TASK_ROUTES == {
        TASK_DELIVER: {"queue": QUEUE},
        TASK_DIGEST: {"queue": QUEUE},
        TASK_PRUNE: {"queue": QUEUE},
    }


def test_beat_entries():
    beat = {**tasks.BEAT_SCHEDULE, **task_config.BEAT_SCHEDULE}
    by_task = {entry["task"]: entry for entry in beat.values()}
    assert set(by_task) == {TASK_DELIVER, TASK_DIGEST, TASK_PRUNE}
    assert by_task[TASK_DELIVER]["schedule"] == 60.0
    assert by_task[TASK_DIGEST]["schedule"] == 3600.0
    prune = by_task[TASK_PRUNE]["schedule"]
    assert isinstance(prune, crontab)
    assert prune.hour == {3} and prune.minute == {0}
    assert all(e["options"]["queue"] == QUEUE for e in beat.values())


def test_tasks_registered_under_their_names():
    assert tasks.deliver_task.name == TASK_DELIVER
    assert tasks.digest_task.name == TASK_DIGEST
    assert tasks.prune_task.name == TASK_PRUNE


def test_task_modules_import_light():
    code = (
        "import sys, sm_notifications.task_config, sm_notifications.tasks\n"
        "heavy = [m for m in ('sm_notifications.models', 'sm_notifications.module', "
        "'sm_notifications.delivery.send', 'sqlmodel') if m in sys.modules]\n"
        "assert not heavy, heavy\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_deliver_task_runs_on_the_worker_session_factory(monkeypatch):
    factory = object()
    seen: list[Any] = []

    async def fake_deliver_due(session_factory: Any, **kw: Any) -> DeliveryStats:
        seen.append((session_factory, kw["runtime_for"]))
        return DeliveryStats(sent=2)

    monkeypatch.setattr(worker, "worker_session_factory", lambda: factory)
    monkeypatch.setattr("sm_notifications.delivery.tick.deliver_due", fake_deliver_due)
    from sm_notifications.delivery.worker_app import worker_runtime

    result = tasks.deliver_task.run()
    assert result is not None and result["sent"] == 2
    assert seen == [(factory, worker_runtime)]


def test_digest_and_prune_are_registered_no_ops_for_now():
    assert tasks.digest_task.run() == {}
    assert tasks.prune_task.run() == {}
