"""The workflows module's public API: the only import path other modules use.

Defining (``workflow``, ``Run``), starting and resuming runs. The start and
resume functions are thin wrappers that import ``sm_workflows.api`` when
called, so importing the contracts stays light (no engine, no models).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from pydantic import BaseModel

from sm_workflows.contracts.registry import (
    WorkflowDef,
    _reset_registry,
    discover_definitions,
    get_definition,
    list_definitions,
    workflow,
)
from sm_workflows.contracts.serialization import dump_json, load_json
from sm_workflows.contracts.types import (
    Delivered,
    NotFound,
    Pending,
    ResumeResult,
    Run,
    Started,
    WaitTimeout,
    WorkflowError,
)
from sm_workflows.core.constants import APPROVE_VIEW_PATH, TOKEN_QUERY

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "Delivered",
    "NotFound",
    "Pending",
    "ResumeResult",
    "Run",
    "Started",
    "WaitTimeout",
    "WorkflowDef",
    "WorkflowError",
    "_reset_registry",
    "approval_path",
    "cancel",
    "discover_definitions",
    "dump_json",
    "get_definition",
    "list_definitions",
    "load_json",
    "resume",
    "resume_by_name",
    "start_workflow",
    "workflow",
]


def approval_path(token: str) -> str:
    """The console path of the approval page for a ``token()``'s raw string.

    Workflows build the link they email from it and prefix the host's public
    origin: ``f"{origin}{approval_path(token)}"``. The page needs a signed-in
    user the token's binding allows.
    """
    return f"{APPROVE_VIEW_PATH}?{TOKEN_QUERY}={quote(token, safe='')}"


async def start_workflow(
    db: AsyncSession,
    name: str,
    input: BaseModel | dict[str, Any],
    *,
    key: str | None = None,
    claims: Iterable[str] = (),
    initiator_user_id: str | None = None,
) -> Started:
    """Insert a ``pending`` run in the caller's transaction (never commits) and
    enqueue its first advance after commit; idempotent on an active ``key``."""
    from sm_workflows import api

    return await api.start_workflow(
        db, name, input, key=key, claims=claims, initiator_user_id=initiator_user_id
    )


async def resume(
    db: AsyncSession, raw_token: str, payload: Any, *, principal: Any = None
) -> ResumeResult:
    """Deliver ``payload`` through a single-use token, in the caller's transaction."""
    from sm_workflows import api

    return await api.resume(db, raw_token, payload, principal=principal)


async def resume_by_name(
    db: AsyncSession, run_id: str, name: str, payload: Any, *, principal: Any
) -> ResumeResult:
    """Deliver ``payload`` to the wait ``name`` of ``run_id`` (the admin form)."""
    from sm_workflows import api

    return await api.resume_by_name(db, run_id, name, payload, principal=principal)


async def cancel(db: AsyncSession, run_id: str) -> bool:
    """Cancel an active run and expire its unconsumed tokens; ``False`` if not active."""
    from sm_workflows import api

    return await api.cancel(db, run_id)
