"""Fixtures shared by the script tests."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
for _path in (str(REPO / "scripts"), str(Path(__file__).resolve().parent)):
    if _path not in sys.path:
        sys.path.insert(0, _path)


@pytest.fixture(scope="module")
def _migrated(tmp_path_factory) -> Path:
    """The host's migrated SQLite database, built once per test module; copy it."""
    path = tmp_path_factory.mktemp("migrated") / "template.db"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "host/alembic.ini", "upgrade", "heads"],
        cwd=REPO,
        env={**os.environ, "SM_DATABASE_URL": f"sqlite+aiosqlite:///{path}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return path


@pytest.fixture
def isolate_crypto_providers():
    """Opt-in isolation for tests that mutate module crypto providers or ``_attached``."""
    from reencrypt_test_support import restore_providers, snapshot_providers

    saved = snapshot_providers()
    try:
        yield
    finally:
        restore_providers(saved)
