"""Shared helpers for isolated host boots and setup overrides in ``host/tests``."""

from __future__ import annotations

import importlib
import shutil
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

_MISSING: Any = object()


async def _setup_done(_app: Any) -> bool:
    return True


def allow_setup_complete(app: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Bypass the first-run setup redirect for the duration of one test."""
    monkeypatch.setattr(app.state.sm.setup_registry, "is_setup_complete", _setup_done)


@asynccontextmanager
async def boot_host_app(
    migrated_sqlite_template: Path,
    db_dir: Path,
    **env: str,
) -> AsyncIterator[Any]:
    """Start ``main:app`` on a private SQLite copy without leaking env or ``sys.modules['main']``.

    ``SM_ENVIRONMENT=testing`` skips dev diagnostics/generation while keeping strict boot checks.
    Both the environment overrides and any pre-existing ``main`` module are restored before
    yielding, so unrelated tests on the same worker never observe this fixture's configuration.
    """
    path = db_dir / "host.db"
    shutil.copy2(migrated_sqlite_template, path)
    previous_main: Any = sys.modules.pop("main", _MISSING)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("SM_DATABASE_URL", f"sqlite+aiosqlite:///{path}")
        mp.setenv("SM_ENVIRONMENT", "testing")
        for key, value in env.items():
            mp.setenv(key, value)
        try:
            app = importlib.import_module("main").app
            lifespan = app.router.lifespan_context(app)
            await lifespan.__aenter__()
        except BaseException:
            if previous_main is _MISSING:
                sys.modules.pop("main", None)
            else:
                sys.modules["main"] = previous_main
            raise
    if previous_main is _MISSING:
        sys.modules.pop("main", None)
    else:
        sys.modules["main"] = previous_main
    try:
        yield app
    finally:
        await lifespan.__aexit__(None, None, None)
