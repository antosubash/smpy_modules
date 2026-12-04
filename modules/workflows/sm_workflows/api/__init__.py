"""Starting, resuming and controlling runs (re-exported by ``sm_workflows.contracts``).

Placeholders until the token and resume engine lands; the signatures are the
ones ``sm_workflows.contracts`` forwards to.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pydantic import BaseModel
    from sqlalchemy.ext.asyncio import AsyncSession

    from sm_workflows.contracts.types import ResumeResult, Started

__all__ = ["cancel", "resume", "resume_by_name", "start_workflow"]

_NOT_YET = "sm_workflows.api is not implemented yet"


async def start_workflow(
    db: AsyncSession,
    name: str,
    input: BaseModel | dict[str, Any],
    *,
    key: str | None = None,
    claims: Iterable[str] = (),
    initiator_user_id: str | None = None,
) -> Started:
    raise NotImplementedError(_NOT_YET)


async def resume(
    db: AsyncSession, raw_token: str, payload: Any, *, principal: Any = None
) -> ResumeResult:
    raise NotImplementedError(_NOT_YET)


async def resume_by_name(
    db: AsyncSession, run_id: str, name: str, payload: Any, *, principal: Any
) -> ResumeResult:
    raise NotImplementedError(_NOT_YET)


async def cancel(db: AsyncSession, run_id: str) -> bool:
    raise NotImplementedError(_NOT_YET)
