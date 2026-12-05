"""The process-wide registry of workflow definitions.

``@workflow`` registers at import. The web app and every worker import the
modules listed under the ``simple_module_workflows.definitions`` entry-point
group through :func:`discover_definitions` (workers never build the app).
"""

from __future__ import annotations

import importlib.metadata
import inspect
import logging
import re
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Final, TypeVar, get_type_hints

from pydantic import BaseModel

from sm_workflows.core.constants import ENTRY_POINT_GROUP

logger = logging.getLogger(__name__)

NAME_RE: Final = re.compile(r"^[a-z][a-z0-9_.-]{1,62}[a-z0-9]$")

WorkflowFn = Callable[[Any, Any], Awaitable[Any]]
F = TypeVar("F", bound=Callable[..., Awaitable[Any]])


@dataclass(frozen=True)
class WorkflowDef:
    """One registered definition.

    ``previous_versions`` maps an older version to the function that finishes
    runs started under it; any other version fails with ``version_mismatch``.
    """

    name: str
    version: int
    fn: WorkflowFn
    input_model: type[BaseModel]
    previous_versions: dict[int, Callable[..., Any]] = field(default_factory=dict)


_registry: dict[str, WorkflowDef] = {}
_lock = threading.Lock()
_discovered = False


def _input_model(fn: Callable[..., Any]) -> type[BaseModel]:
    """The annotation of ``fn``'s second positional parameter, a ``BaseModel``."""
    params = [
        p
        for p in inspect.signature(fn).parameters.values()
        if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
    ]
    if len(params) < 2:
        raise TypeError(f"{fn.__qualname__} must take (run, input)")
    hints = get_type_hints(fn)
    model = hints.get(params[1].name)
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        raise TypeError(
            f"{fn.__qualname__}: annotate the input parameter with a pydantic BaseModel subclass"
        )
    return model


def workflow(
    name: str,
    *,
    version: int,
    previous_versions: dict[int, Callable[..., Any]] | None = None,
) -> Callable[[F], F]:
    """Register the decorated ``async def fn(run, data: Model)`` as ``name``."""
    if not NAME_RE.match(name):
        raise ValueError(f"invalid workflow name {name!r}: must match {NAME_RE.pattern}")
    if version < 1:
        raise ValueError(f"workflow {name!r}: version must be >= 1")
    previous = dict(previous_versions or {})
    if version in previous or any(v < 1 for v in previous):
        raise ValueError(
            f"workflow {name!r}: previous_versions must name older versions, not {version}"
        )

    def decorate(fn: F) -> F:
        definition = WorkflowDef(
            name=name,
            version=version,
            fn=fn,
            input_model=_input_model(fn),
            previous_versions=previous,
        )
        with _lock:
            existing = _registry.get(name)
            if existing is not None and existing.fn is not fn:
                raise ValueError(f"workflow {name!r} is already registered by another function")
            _registry[name] = definition
        return fn

    return decorate


def get_definition(name: str) -> WorkflowDef | None:
    return _registry.get(name)


def list_definitions() -> tuple[WorkflowDef, ...]:
    return tuple(_registry[name] for name in sorted(_registry))


def discover_definitions() -> None:
    """Import every module listed under the definitions entry-point group,
    once per process. A failing entry point is logged and skipped."""
    global _discovered
    with _lock:
        if _discovered:
            return
        _discovered = True
    for ep in importlib.metadata.entry_points(group=ENTRY_POINT_GROUP):
        try:
            ep.load()
        except Exception:
            logger.warning(
                "workflows: failed loading definitions entry point %s", ep.name, exc_info=True
            )


def _reset_registry() -> None:
    """Forget every definition and the discovery flag. For tests."""
    global _discovered
    with _lock:
        _registry.clear()
        _discovered = False
