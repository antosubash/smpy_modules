"""The delivery worker's host settings and user directory: a headless app.

An adapted copy of ``sm_events.reminders.worker_app`` (a parity family in
``scripts/tests/parity_families.py``). A Celery worker never builds the app, but the
email addresses live behind the app's user directory and membership store, so this
builds one with the framework's factory - without running a lifespan or provisioning a
secret key - caches it per process for a while, and reads the stored settings into it
before each tick. A failed build or settings read fails closed for a minute: no runtime,
nothing claimed, the rows wait for the next tick.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from sm_notifications.core.constants import WORKER_APP_TTL_SECONDS
from sm_notifications.delivery.runtime import DeliveryRuntime, web_runtime

__all__ = [
    "RETRY_SECONDS",
    "TTL_SECONDS",
    "NoSecretKey",
    "delivery_runtime",
    "reset_worker_app",
    "worker_runtime",
    "worker_runtime_supported",
]

logger = logging.getLogger(__name__)

TTL_SECONDS = WORKER_APP_TTL_SECONDS
RETRY_SECONDS = 60.0
"""How long after a failure nothing is rebuilt."""

_lock = threading.Lock()


@dataclass
class _Built:
    app: Any
    at: float
    pid: int


_built: _Built | None = None
_failed_until: float = 0.0
_clock = time.monotonic


class NoSecretKey(RuntimeError):  # noqa: N818 - a refusal, named for what is missing
    """No signing key in the environment or the database: building the app would create it,
    and a worker must never provision a deployment's session key."""


def _has_key(bootstrap: Any) -> bool:
    from simple_module_hosting.config._preapp_config import load_host_overrides

    if "secret_key" in bootstrap.model_fields_set and bootstrap.secret_key:
        return True
    stored = load_host_overrides(bootstrap.database_url, strict=True)
    return bool(stored.get("secret_key", (None, None))[0])


def _merge(bootstrap: Any) -> Any:
    from simple_module_hosting import merge_host_settings

    return merge_host_settings(bootstrap)


def _settings() -> Any:
    """The host's settings, refusing when merging them would have to create a key."""
    from simple_module_hosting.config.bootstrap_settings import BootstrapSettings

    bootstrap = BootstrapSettings()
    if not _has_key(bootstrap):
        raise NoSecretKey
    return _merge(bootstrap)


def _create_app(settings: Any) -> Any:
    from simple_module_hosting import create_app

    return create_app(settings)


def _db_factory() -> Any:
    from sm_notifications.core.worker import worker_session_factory

    return worker_session_factory()


async def _hydrate_default(app: Any, db: Any) -> None:
    """Read every registered settings object from the database into ``app.state``, as the
    lifespan does at start (the worker's app never starts one) and a save on the Settings screen
    does in the web process: ``host.public_base_url`` stored only in the database is otherwise
    ``""`` here while the web side says it is set. Env still outranks the database (the
    framework's own precedence)."""
    from simple_module_core.settings.module_settings import get_module_settings_registry
    from simple_module_core.settings.settings_hydrate import hydrate_settings
    from simple_module_db.queries.stored_settings import (
        SessionOverrideSource,
        settings_table_exists,
    )

    registry = get_module_settings_registry(app)
    if registry is None or not await settings_table_exists(db):
        return
    store = SessionOverrideSource(db)
    for package, cls in registry.items():
        services = getattr(app.state, package, None)
        if services is None:
            continue
        try:
            services.settings = await hydrate_settings(cls, store, package, lenient=True)
        except Exception as exc:  # keep what it had; the class only, a value can be a secret
            logger.warning(
                "notifications: could not read %s settings for the worker (%s)",
                package,
                type(exc).__name__,
            )
            await db.rollback()


async def _hydrate_services(app: Any, db: Any) -> None:
    """Hydrate into notifications' own container too: the runtime reads its settings and
    public origin from the app. Never installed process-wide - in eager mode this runs in
    the web process, whose installed instance must stay the web app's."""
    from sm_notifications.core.settings import attach_services, origin_of

    services = attach_services(app)  # the container the stored settings hydrate into
    await _hydrate_default(app, db)
    services.public_origin = origin_of(app)


_hydrate: Any = _hydrate_services
"""Replaced in a test of an app with no settings registry."""


def _build() -> Any:
    with _lock:
        app = _create_app(_settings())
        sm = app.state.sm
        if getattr(sm, "db", None) is None:
            sm.db = SimpleNamespace(session_factory=_db_factory())
        return app


def _fail(exc: BaseException) -> None:
    global _failed_until
    _failed_until = _clock() + RETRY_SECONDS
    logger.warning(
        "notifications: the delivery worker runtime is unavailable (%s)", type(exc).__name__
    )


def worker_runtime_supported() -> bool:
    """False for a short while after a failed build or settings read. A worker's failure is seen
    by this process only; the web process cannot see it and reports its own state."""
    return _clock() >= _failed_until


def reset_worker_app() -> None:
    """Forget the app and any failure (``worker_process_init``, tests)."""
    global _built, _failed_until
    _built, _failed_until = None, 0.0


async def worker_runtime(db: Any) -> DeliveryRuntime | None:
    """The runtime for one tick, or ``None`` (fail closed)."""
    global _built
    now = _clock()
    if now < _failed_until:
        return None
    built = _built
    if built is None or built.pid != os.getpid() or now - built.at >= TTL_SECONDS:
        try:
            app = await asyncio.to_thread(_build)
        except Exception as exc:  # the class only: a message can quote settings
            _fail(exc)
            return None
        built = _built = _Built(app, now, os.getpid())
    try:
        await _hydrate(built.app, db)
    except Exception as exc:
        _fail(exc)
        return None
    return web_runtime(built.app)


async def delivery_runtime(db: Any) -> DeliveryRuntime | None:
    """The runtime a deliver pass uses: the app this process serves when there is one (an
    eager task in the web process), else the headless worker app."""
    from sm_notifications.core.settings import live_app

    app = live_app()
    return web_runtime(app) if app is not None else await worker_runtime(db)
