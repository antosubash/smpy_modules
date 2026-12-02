"""Module-scoped state container plus the module-global holder.

``AiServices`` is stored as ``app.state.sm_ai`` by
:meth:`AiModule.register_settings` (via ``register_module_settings``); the
hosting lifespan hydrates ``settings`` from the DB before ``on_startup`` and
``settings.module_settings.reload.apply_changes_and_reload`` hot-swaps it on save — both by
assigning ``services.settings`` on the *same instance*.

``install`` keeps a module-global reference to that instance so
``sm_ai.contracts`` works by direct import: consumers never touch app.state
and pass no sessions.

A process that never registered the module — a Celery worker, a script —
has no holder; ``current_settings`` then hydrates lazily through
``sm_ai.core.worker_settings`` (#100) instead of failing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from sm_ai.core import worker_settings
from sm_ai.core.settings import AiSettings

if TYPE_CHECKING:
    from pydantic_ai import CancellationToken

    from sm_ai.agents.registry import AgentRegistry
    from sm_ai.threads.protocol import ThreadStore


def _default_agent_registry() -> AgentRegistry:
    from sm_ai.agents.registry import AgentRegistry

    return AgentRegistry()


def _default_thread_store() -> ThreadStore:
    from sm_ai.threads.store import SqlModelThreadStore

    return SqlModelThreadStore()


@dataclass
class AiServices:
    """AI module singletons stored on ``app.state.sm_ai``."""

    settings: AiSettings
    agent_registry: AgentRegistry = field(default_factory=_default_agent_registry)
    thread_store: ThreadStore = field(default_factory=_default_thread_store)
    active_cancellations: dict[str, CancellationToken] = field(default_factory=dict)
    tenancy: Any = None
    tenant_header: str | None = None
    session_factory: Any = None

    def register_cancel_token(self, thread_id: str, token: CancellationToken) -> None:
        """Track an active in-process run's cancellation token for fast-path cancel."""
        self.active_cancellations[thread_id] = token

    def cancel_local(self, thread_id: str) -> bool:
        """Trigger the in-process ``CancellationToken`` for ``thread_id`` if active."""
        token = self.active_cancellations.get(thread_id)
        if token is None:
            return False
        token.cancel()
        return True

    def clear_cancel_token(self, thread_id: str, token: CancellationToken) -> None:
        """Remove ``token`` only if it is still the registered token for ``thread_id``."""
        if self.active_cancellations.get(thread_id) is token:
            self.active_cancellations.pop(thread_id, None)


def get_app_services(app: Any) -> AiServices:
    """Return ``app.state.sm_ai``, creating a default container if absent (tests)."""
    existing = getattr(app.state, "sm_ai", None)
    if isinstance(existing, AiServices):
        return existing
    created = AiServices(settings=current_settings())
    app.state.sm_ai = created
    return created


_current: AiServices | None = None


def install(services: AiServices) -> AiServices:
    """Record the host's AiServices instance; returns it for the factory."""
    global _current
    _current = services
    return services


def reset() -> None:
    """Drop the installed instance and the lazy cache (tests only)."""
    global _current
    _current = None
    worker_settings.reset()


def invalidate() -> None:
    """Re-read settings on the next call where no holder is installed.

    A no-op for the web host, whose holder is hot-swapped on save.
    """
    worker_settings.invalidate()


def current_settings() -> AiSettings:
    """The hydrated settings of the running host — or, with no host, of the DB."""
    if _current is None:
        return worker_settings.load()
    return _current.settings


def current_session_factory() -> Any:
    """The running host's async session factory, or ``None`` when no host is installed."""
    if _current is None:
        return None
    return _current.session_factory


def is_installed() -> bool:
    """Whether a web host (or test harness) has installed ``AiServices``."""
    return _current is not None
