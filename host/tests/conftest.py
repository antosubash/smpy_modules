"""Shared host test fixtures: one migration run, plus session apps for read-only suites."""

from __future__ import annotations

import fcntl
import importlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import pytest_asyncio
from simple_module_hosting import Settings, create_app

REPO = Path(__file__).resolve().parents[2]
_HOST_DIR = str(REPO / "host")
_TESTS_DIR = str(Path(__file__).resolve().parent)
for _path in (_HOST_DIR, _TESTS_DIR):
    if _path not in sys.path:
        # simple_module_test 0.0.50 defaults to --import-mode=importlib, which does
        # not add host/tests to sys.path for sibling helpers (shape_compare, etc.).
        sys.path.insert(0, _path)

# What ``main.py`` imports before ``create_app``: records seals its collection
# registry in the first app any test builds.
import records_collections  # noqa: E402, F401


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


@pytest.fixture(scope="session")
def host_app():
    """Unstarted host app shared per worker by read-only wiring, menu, and i18n tests."""
    return create_app(Settings(_env_file=None, i18n_supported_locales=["en", "de"]))


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def readonly_booted_host(
    migrated_sqlite_template: Path, tmp_path_factory: pytest.TempPathFactory
):
    """Started ``main:app`` shared per worker against its own SQLite copy.

    For tests that inspect lifespan-wired routes, subscribers, and read-only HTTP
    behaviour (tests that mutate settings or DB state must build their own app).
    """
    path = tmp_path_factory.mktemp("host-readonly") / "host.db"
    shutil.copy2(migrated_sqlite_template, path)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("SM_DATABASE_URL", f"sqlite+aiosqlite:///{path}")
        sys.modules.pop("main", None)
        try:
            app = importlib.import_module("main").app
            async with app.router.lifespan_context(app):
                yield app
        finally:
            sys.modules.pop("main", None)
