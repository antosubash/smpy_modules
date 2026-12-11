"""`make worker` and CI's `bg-tasks` job share one canonical Celery queue list.

Adding a module that routes tasks to a new Celery queue must update
`scripts/worker_queues.py` (or a dedicated `worker-*` target) so neither local
workers nor CI's background-tasks smoke silently ignore its tasks.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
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


def _make_stub_env(tmp_path: Path, python_body: str) -> tuple[Path, dict[str, str], Path, Path]:
    """Build a minimal PATH with stub `uv`, `python`, and `celery` (no system `python3`)."""
    bin_dir = tmp_path / "bin"
    venv_bin = tmp_path / "venv-bin"
    bin_dir.mkdir()
    venv_bin.mkdir()
    for tool in ("make", "sh", "test"):
        resolved = shutil.which(tool)
        if resolved:
            (bin_dir / tool).symlink_to(resolved)

    uv_log = tmp_path / "uv.log"
    celery_log = tmp_path / "celery.log"

    uv_stub = bin_dir / "uv"
    uv_stub.write_text(
        f"#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{uv_log}"\n'
        f'while [ "$#" -gt 0 ]; do\n'
        f'  case "$1" in\n'
        f"    run|--no-sync) shift ;;\n"
        f"    --project) shift 2 ;;\n"
        f"    *) break ;;\n"
        f"  esac\n"
        f"done\n"
        f'PATH="{venv_bin}:$PATH" exec "$@"\n'
    )
    uv_stub.chmod(uv_stub.stat().st_mode | stat.S_IXUSR)

    python_stub = venv_bin / "python"
    python_stub.write_text(f"#!/bin/sh\n{python_body}\n")
    python_stub.chmod(python_stub.stat().st_mode | stat.S_IXUSR)

    celery_stub = venv_bin / "celery"
    celery_stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{celery_log}"\n')
    celery_stub.chmod(celery_stub.stat().st_mode | stat.S_IXUSR)

    assert shutil.which("python3", path=str(bin_dir)) is None
    env = {**os.environ, "PATH": str(bin_dir)}
    return bin_dir / "make", env, uv_log, celery_log


def test_worker_queues_list_is_well_formed() -> None:
    queues = worker_queues.WORKER_QUEUES
    assert queues, "WORKER_QUEUES must not be empty"
    assert all(q and "," not in q and q == q.strip() for q in queues)
    assert len(queues) == len(set(queues)), "WORKER_QUEUES contains duplicates"
    dedicated = _dedicated_queues_from_makefile((REPO / "Makefile").read_text())
    assert dedicated, "Expected dedicated worker-* targets in Makefile"
    assert set(queues).isdisjoint(dedicated)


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
    dedicated = _dedicated_queues_from_makefile((REPO / "Makefile").read_text())
    configured = set(worker_queues.WORKER_QUEUES) | dedicated
    assert default_queue in worker_queues.WORKER_QUEUES
    assert set(worker_queues.WORKER_QUEUES).isdisjoint(dedicated)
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
    if not shutil.which("make"):
        pytest.skip("make is not installed")

    make_bin, env, uv_log, celery_log = _make_stub_env(
        tmp_path,
        f'exec "{sys.executable}" "$@"',
    )

    # Dry run must not invoke `uv` (avoids unintended venv sync on `make -n worker`).
    dry_run = subprocess.run(
        [str(make_bin), "-n", "worker"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "scripts/worker_queues.py" in dry_run.stdout
    assert not uv_log.exists(), "make -n worker must not invoke uv"

    # Real run passes the canonical `-Q` list to Celery and uses `--no-sync` for resolution.
    subprocess.run(
        [str(make_bin), "worker"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    uv_calls = uv_log.read_text().splitlines()
    assert uv_calls[0].startswith("run --no-sync --project host python scripts/worker_queues.py")
    assert f"-Q {worker_queues.worker_queues_arg()}" in celery_log.read_text()

    # Documented `CELERY=...` override (e.g. extra PYTHONPATH for plugins) is honored.
    override_log = tmp_path / "override.log"
    override_bin = tmp_path / "custom-celery"
    override_bin.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" > "{override_log}"\n')
    override_bin.chmod(override_bin.stat().st_mode | stat.S_IXUSR)
    subprocess.run(
        [str(make_bin), "worker", f"CELERY={override_bin}"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert f"-Q {worker_queues.worker_queues_arg()}" in override_log.read_text()


@pytest.mark.parametrize(
    "python_body",
    [
        "exit 0",  # empty stdout
        "exit 1",  # non-zero exit status
    ],
)
def test_makefile_worker_fails_fast_when_queue_resolution_fails(
    tmp_path: Path,
    python_body: str,
) -> None:
    if not shutil.which("make"):
        pytest.skip("make is not installed")

    make_bin, env, _uv_log, celery_log = _make_stub_env(tmp_path, python_body)
    run = subprocess.run(
        [str(make_bin), "worker"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode != 0
    assert not celery_log.exists(), "Celery must not start when queue resolution fails"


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
    assert 'test -n "$WORKER_QUEUES"' in run_script
    assert '-Q "$WORKER_QUEUES"' in run_script
