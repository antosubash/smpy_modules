"""One migration run, with a private SQLite copy for each host test."""

from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    # simple_module_test 0.0.50 defaults to --import-mode=importlib, which does
    # not add host/tests to sys.path for sibling helpers (shape_compare, etc.).
    sys.path.insert(0, _TESTS_DIR)


@pytest.fixture(scope="session")
def migrated_sqlite_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.getbasetemp()
    if os.environ.get("PYTEST_XDIST_WORKER"):
        root = root.parent
    template = root / "host-template.db"
    with (root / "host-template.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not template.exists():
            building = root / "host-template.building.db"
            result = subprocess.run(
                [sys.executable, "-m", "alembic", "-c", "host/alembic.ini", "upgrade", "heads"],
                cwd=REPO,
                env={**os.environ, "SM_DATABASE_URL": f"sqlite+aiosqlite:///{building}"},
                capture_output=True,
                text=True,
                check=False,
            )
            assert result.returncode == 0, result.stderr[-2000:]
            # Publish only a completed migration; another worker may have been waiting.
            building.replace(template)
    return template


@pytest.fixture
def migrated_db(migrated_sqlite_template: Path, tmp_path: Path) -> Path:
    path = tmp_path / "host.db"
    shutil.copy2(migrated_sqlite_template, path)
    return path
