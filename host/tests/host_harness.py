"""Shared helpers for isolated host boots and setup overrides in ``host/tests``."""

from __future__ import annotations

import importlib
import shutil
import sys
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

_MISSING: Any = object()
_CRYPTO_MODULES = (
    "sm_ai.core.crypto",
    "sm_billing.core.crypto",
    "sm_events.core.crypto",
    "sm_newsletter.core.crypto",
    "sm_notifications.core.crypto",
    "sm_records.core.crypto",
    "sm_webhooks.core.crypto",
    "sm_workflows.core.secret",
)


async def _setup_done(_app: Any) -> bool:
    return True


def allow_setup_complete(app: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Bypass the first-run setup redirect for the duration of one test."""
    monkeypatch.setattr(app.state.sm.setup_registry, "is_setup_complete", _setup_done)


def _snapshot_app_globals() -> tuple[Any, Any, Any, list[tuple[Any, Any, Any]]]:
    from sm_images.core.notifications import runtime as images_notifications
    from sm_images.core.storage import intents as images_intents
    from sm_images.pipeline import runtime as images_runtime

    crypto_saved: list[tuple[Any, Any, Any]] = []
    for mod_name in _CRYPTO_MODULES:
        mod = sys.modules.get(mod_name)
        if mod is None:
            continue
        crypto_saved.append(
            (mod, getattr(mod, "_secret_provider", _MISSING), getattr(mod, "_attached", _MISSING))
        )
    return (
        images_intents._default_factory,
        images_runtime._runtime,
        images_notifications._app_ref,
        crypto_saved,
    )


def _restore_app_globals(saved: tuple[Any, Any, Any, list[tuple[Any, Any, Any]]]) -> None:
    from sm_images.core.notifications import runtime as images_notifications
    from sm_images.core.storage import intents as images_intents
    from sm_images.pipeline import runtime as images_runtime

    factory, runtime, app_ref, crypto_saved = saved
    images_intents.use_session_factory(factory)
    images_runtime.use_runtime(runtime)
    images_notifications._app_ref = app_ref
    for mod, provider, attached in crypto_saved:
        if provider is not _MISSING:
            mod._secret_provider = provider
        if attached is not _MISSING:
            mod._attached = attached


def _restore_main_module(previous_main: Any) -> None:
    if previous_main is _MISSING:
        sys.modules.pop("main", None)
    else:
        sys.modules["main"] = previous_main


@asynccontextmanager
async def boot_host_app(
    migrated_sqlite_template: Path,
    db_dir: Path,
    **env: str,
) -> AsyncIterator[Any]:
    """Start ``main:app`` on a private SQLite copy without leaking env, ``main``, or app globals.

    ``SM_ENVIRONMENT=testing`` skips dev diagnostics/generation while keeping strict boot checks.
    Environment overrides and any pre-existing ``main`` module are restored before yielding;
    images' global runtime/factory/app ref and module crypto providers are restored after shutdown.
    """
    path = db_dir / "host.db"
    shutil.copy2(migrated_sqlite_template, path)
    saved_globals = _snapshot_app_globals()
    async with AsyncExitStack() as stack:
        # Registered before lifespan entry so restoration runs after shutdown clears globals.
        stack.callback(_restore_app_globals, saved_globals)
        previous_main: Any = sys.modules.pop("main", _MISSING)
        try:
            with pytest.MonkeyPatch.context() as mp:
                mp.setenv("SM_DATABASE_URL", f"sqlite+aiosqlite:///{path}")
                mp.setenv("SM_ENVIRONMENT", "testing")
                for key, value in env.items():
                    mp.setenv(key, value)
                app = importlib.import_module("main").app
                await stack.enter_async_context(app.router.lifespan_context(app))
        finally:
            _restore_main_module(previous_main)
        yield app
