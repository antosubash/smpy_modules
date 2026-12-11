"""`make worker` and CI's `bg-tasks` job share one canonical Celery queue list.

Adding a module that routes tasks to a new Celery queue must update
`scripts/worker_queues.py` (or a dedicated `worker-*` target) so neither local
workers nor CI's background-tasks smoke silently ignore its tasks.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml
from background_tasks.core.settings import BackgroundTasksSettings
from background_tasks.worker.celery_app import _discover_task_packages
from background_tasks.worker.task_routing import load_task_configs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import worker_queues

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "worker_queues.py"


def _declared_module_queues() -> set[str]:
    """Every queue declared by installed modules' `task_config` plus the host default."""
    queues: set[str] = {BackgroundTasksSettings().task_default_queue}
    configs = load_task_configs(_discover_task_packages())
    for cfg in configs.values():
        if cfg.queues:
            queues.update(cfg.queues)
        for route in cfg.routes.values():
            queue = route.get("queue")
            if isinstance(queue, str) and queue:
                queues.add(queue)
    return queues


def test_worker_queues_list_is_well_formed() -> None:
    queues = worker_queues.WORKER_QUEUES
    assert queues, "WORKER_QUEUES must not be empty"
    assert all(q and "," not in q and q == q.strip() for q in queues)
    assert len(queues) == len(set(queues)), "WORKER_QUEUES contains duplicates"
    assert set(queues).isdisjoint(worker_queues.DEDICATED_WORKER_QUEUES)


def test_worker_queues_script_cli_prints_canonical_list() -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == worker_queues.worker_queues_arg()


def test_worker_queues_cover_every_installed_module_queue() -> None:
    declared = _declared_module_queues()
    configured = set(worker_queues.WORKER_QUEUES) | set(worker_queues.DEDICATED_WORKER_QUEUES)
    assert BackgroundTasksSettings().task_default_queue in worker_queues.WORKER_QUEUES
    missing = declared - configured
    extra = configured - declared
    assert not missing, (
        f"Installed module queues missing from scripts/worker_queues.py: {sorted(missing)}"
    )
    assert not extra, (
        f"Stale queues in scripts/worker_queues.py not declared by any module: {sorted(extra)}"
    )


def test_makefile_worker_uses_canonical_queue_script() -> None:
    makefile = (REPO / "Makefile").read_text()
    assert re.search(
        r"^WORKER_QUEUES\s*=\s*\$\(or \$\(shell python3 scripts/worker_queues\.py\),",
        makefile,
        re.M,
    ), "Makefile WORKER_QUEUES must read scripts/worker_queues.py"

    worker_recipe = re.search(r"^worker:\n((?:\t.*\n)+)", makefile, re.M)
    assert worker_recipe, "Makefile has no worker target"
    assert "-Q $(WORKER_QUEUES)" in worker_recipe.group(1)

    dedicated_in_makefile = set(
        re.findall(
            r"^worker-[a-z0-9-]+:\n\t\$\(CELERY\) worker [^\n]*-Q ([a-z0-9_]+)",
            makefile,
            re.M,
        )
    )
    assert dedicated_in_makefile == set(worker_queues.DEDICATED_WORKER_QUEUES)

    if shutil.which("make") and shutil.which("node"):
        dry_run = subprocess.run(
            ["make", "-n", "worker"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        )
        assert f"-Q {worker_queues.worker_queues_arg()}" in dry_run.stdout


def test_ci_bg_tasks_worker_uses_canonical_queue_script() -> None:
    ci = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text())
    bg_tasks = ci["jobs"]["bg-tasks"]
    worker_steps = [
        step
        for step in bg_tasks["steps"]
        if "celery -A worker:celery worker" in step.get("run", "")
    ]
    assert len(worker_steps) == 1, "Expected exactly one Celery worker start step in bg-tasks"
    run_script = worker_steps[0]["run"]
    assert 'WORKER_QUEUES="$(python3 scripts/worker_queues.py)"' in run_script
    assert '-Q "$WORKER_QUEUES"' in run_script
