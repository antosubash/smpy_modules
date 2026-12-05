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
    digest = by_task[TASK_DIGEST]["schedule"]
    assert isinstance(digest, crontab)
    assert digest.minute == {0} and digest.hour == set(range(24))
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
    from sm_notifications.delivery.worker_app import delivery_runtime

    result = tasks.deliver_task.run()
    assert result is not None and result["sent"] == 2
    assert seen == [(factory, delivery_runtime)]


async def test_an_eager_kick_leaves_the_installed_services_alone(monkeypatch):
    """Eager mode: the task runs on a thread of the web process, on the live app."""
    from types import SimpleNamespace

    from sm_notifications.core import settings
    from sm_notifications.core.settings import (
        NotificationsServices,
        NotificationsSettings,
        install,
        register_live_app,
    )
    from sm_notifications.delivery import worker_app

    web = install(NotificationsServices(settings=NotificationsSettings()))
    live = SimpleNamespace(
        state=SimpleNamespace(
            sm_notifications=web,
            sm=SimpleNamespace(settings=SimpleNamespace(public_base_url="https://live.example")),
        )
    )
    register_live_app(live)
    built: list[Any] = []
    monkeypatch.setattr(worker_app, "_create_app", lambda s: built.append(s))
    seen: list[Any] = []

    async def fake_deliver_due(session_factory: Any, **kw: Any) -> DeliveryStats:
        seen.append(await kw["runtime_for"](None))
        return DeliveryStats()

    monkeypatch.setattr(worker, "worker_session_factory", lambda: object())
    monkeypatch.setattr("sm_notifications.delivery.tick.deliver_due", fake_deliver_due)
    try:
        assert tasks.deliver_task.run() is None  # a running loop: on a thread
        worker.join_eager_tasks(5)
        (runtime,) = seen
        assert runtime.public_base_url == "https://live.example"
        assert built == [] and settings._current is web
    finally:
        settings.reset()


def test_digest_and_prune_tasks_run_on_the_worker_session_factory(monkeypatch):
    from sm_notifications.delivery.worker_app import delivery_runtime

    factory = object()
    seen: list[Any] = []

    def fake(result: int):
        async def run(session_factory: Any, **kw: Any) -> int:
            seen.append((session_factory, kw["runtime_for"]))
            return result

        return run

    monkeypatch.setattr(worker, "worker_session_factory", lambda: factory)
    monkeypatch.setattr("sm_notifications.delivery.digest.digest_due", fake(3))
    monkeypatch.setattr("sm_notifications.core.retention.prune_due", fake(7))
    assert tasks.digest_task.run() == {"sent": 3}
    assert tasks.prune_task.run() == {"deleted": 7}
    assert seen == [(factory, delivery_runtime)] * 2
