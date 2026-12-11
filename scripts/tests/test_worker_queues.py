"""`make worker` and CI's `bg-tasks` job share one canonical Celery queue list.

Adding a module that routes tasks to a new Celery queue must update
`scripts/worker_queues.py` (or a dedicated `worker-*` target) so neither local
workers nor CI's background-tasks smoke silently ignore its tasks.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from background_tasks.core.settings import BackgroundTasksSettings
from background_tasks.worker.celery_app import _discover_task_packages
from background_tasks.worker.task_routing import (
    ModuleTaskConfig,
    load_task_configs,
    route_queue,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import worker_queues

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "worker_queues.py"


def _default_queue() -> str:
    """The framework's declared default queue, independent of caller env vars."""
    default = BackgroundTasksSettings.model_fields["task_default_queue"].default
    assert isinstance(default, str) and default
    return default


def _queues_from_configs(configs: dict[str, ModuleTaskConfig], default_queue: str) -> set[str]:
    """Collect every queue declared by module `task_config` objects plus the default."""
    queues: set[str] = {default_queue}
    for cfg in configs.values():
        if cfg.queues:
            queues.update(cfg.queues)
        for route in cfg.routes.values():
            queue = route_queue(route)
            if queue:
                queues.add(queue)
    return queues


def _declared_module_queues() -> set[str]:
    """Every queue declared by installed modules' `task_config` plus the host default."""
    return _queues_from_configs(load_task_configs(_discover_task_packages()), _default_queue())


def _dedicated_queues_from_makefile(makefile: str) -> set[str]:
    """Extract every queue name listed in dedicated `worker-*` targets' `-Q` flags."""
    queues: set[str] = set()
    for match in re.finditer(
        r"^worker-[a-z0-9-]+:\n\t\$\(CELERY\) worker [^\n]*-Q (\S+)",
        makefile,
        re.M,
    ):
        for queue in match.group(1).split(","):
            if queue:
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


def test_queues_from_configs_handles_string_and_mapping_routes() -> None:
    configs = {
        "example": ModuleTaskConfig(
            package="example",
            routes={
                "example.str_task": "str_queue",
                "example.dict_task": {"queue": "dict_queue"},
            },
        )
    }
    declared = _queues_from_configs(configs, "default")
    assert declared == {"default", "str_queue", "dict_queue"}


def test_worker_queues_cover_every_installed_module_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SM_BG_TASKS_TASK_DEFAULT_QUEUE", "custom_env_default")
    default_queue = _default_queue()
    declared = _declared_module_queues()
    configured = set(worker_queues.WORKER_QUEUES) | set(worker_queues.DEDICATED_WORKER_QUEUES)
    assert default_queue in worker_queues.WORKER_QUEUES
    missing = declared - configured
    extra = configured - declared
    assert not missing, (
        f"Installed module queues missing from scripts/worker_queues.py: {sorted(missing)}"
    )
    assert not extra, (
        f"Stale queues in scripts/worker_queues.py not declared by any module: {sorted(extra)}"
    )


def test_dedicated_makefile_parser_captures_comma_separated_queues() -> None:
    sample = "worker-imports:\n\t$(CELERY) worker -l info -Q images_imports,default -c 1\n"
    assert _dedicated_queues_from_makefile(sample) == {"images_imports", "default"}


def test_makefile_worker_uses_canonical_queue_script(tmp_path: Path) -> None:
    makefile = (REPO / "Makefile").read_text()
    assert re.search(
        r"^WORKER_QUEUES\s*=\s*\$\(or \$\(shell [^\n]*"
        r"uv run --project host python scripts/worker_queues\.py",
        makefile,
        re.M,
    ), "Makefile WORKER_QUEUES must resolve scripts/worker_queues.py via uv"

    worker_recipe = re.search(r"^worker:\n((?:\t.*\n)+)", makefile, re.M)
    assert worker_recipe, "Makefile has no worker target"
    assert "-Q $(WORKER_QUEUES)" in worker_recipe.group(1)

    dedicated_in_makefile = _dedicated_queues_from_makefile(makefile)
    assert dedicated_in_makefile == set(worker_queues.DEDICATED_WORKER_QUEUES)
    assert dedicated_in_makefile.isdisjoint(worker_queues.WORKER_QUEUES)

    make_bin = shutil.which("make")
    uv_bin = shutil.which("uv")
    if make_bin and uv_bin:
        # Expose `make`, `uv`, and a minimal POSIX shell without standalone `python3` on PATH.
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        for tool in ("make", "uv", "sh", "printf", "echo"):
            resolved = shutil.which(tool)
            if resolved:
                (bin_dir / tool).symlink_to(resolved)
        assert shutil.which("python3", path=str(bin_dir)) is None
        env = {**os.environ, "PATH": str(bin_dir)}
        run = subprocess.run(
            [str(bin_dir / "make"), "worker", "CELERY=echo"],
            cwd=REPO,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert f"-Q {worker_queues.worker_queues_arg()}" in run.stdout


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
    assert 'WORKER_QUEUES="$(uv run --no-sync python scripts/worker_queues.py)"' in run_script
    assert '-Q "$WORKER_QUEUES"' in run_script
