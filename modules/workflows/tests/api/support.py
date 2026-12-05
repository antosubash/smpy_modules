"""Helpers the API tests share: start or resume in a session of their own."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from pydantic import BaseModel
from sm_workflows import api

ADMIN_PRINCIPAL = SimpleNamespace(id="admin-1", roles=["admin"])
VIEWER_PRINCIPAL = SimpleNamespace(id="viewer-1", roles=["viewer"])


class Decision(BaseModel):
    approved: bool
    note: str = ""


async def start(sf, name: str, input: Any = None, **kw: Any):
    async with sf() as db:
        started = await api.start_workflow(db, name, input or {}, **kw)
        await db.commit()
        return started


async def resume(sf, raw: str, payload: Any, *, principal: Any = None):
    async with sf() as db:
        result = await api.resume(db, raw, payload, principal=principal)
        await db.commit()
        return result


async def resume_by_name(
    sf, run_id: str, name: str, payload: Any, *, principal: Any, allow_unbound: bool = True
):
    async with sf() as db:
        result = await api.resume_by_name(
            db, run_id, name, payload, principal=principal, allow_unbound=allow_unbound
        )
        await db.commit()
        return result


async def control(sf, fn, run_id: str, *args) -> bool:
    """Run an operator call (cancel, retry, replay_from) in a session of its own."""
    async with sf() as db:
        done = await fn(db, run_id, *args)
        await db.commit()
        return done
