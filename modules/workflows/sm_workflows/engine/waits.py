"""``run.token`` and ``run.wait_for``: the engine side of resume tokens.

A token call is recorded as a ``token`` step named ``token:<name>`` (step
names are unique per run, and the wait it serves is recorded under the bare
``<name>``). A wait is recorded as a ``wait`` step that stays ``waiting``
until it settles: with the delivered payload, or with ``{"timeout": true}``.

Delivery beats timeout: the timeout path first closes the token with an
atomic conditional update, so a payload consumed before it wins and one
arriving after it finds the token expired (``NotFound``) - never both.

A delivered payload the wait's ``model`` rejects does not fail the run: the
token is reopened, the wait step stays ``waiting`` with a short ``rejected``
summary in its output, and the run waits for a valid answer.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

from pydantic import ValidationError
from simple_module_core.runtime.datetimes import utcnow

from sm_workflows.contracts.types import M, WaitTimeout, WorkflowError
from sm_workflows.core.notifications import notify_approval_requested
from sm_workflows.core.status import RunStatus, StepKind, StepStatus
from sm_workflows.engine import store, tokens
from sm_workflows.engine.suspend import Suspend

if TYPE_CHECKING:
    from sm_workflows.engine.context import RunContext
    from sm_workflows.engine.store import StepRecord

__all__ = ["TOKEN_STEP_PREFIX", "token", "token_step_name", "wait_for"]

logger = logging.getLogger(__name__)

TOKEN_STEP_PREFIX: Final = "token:"  # noqa: S105 - a step-name prefix, not a secret
MAX_REJECTED_LEN: Final = 500


def token_step_name(name: str) -> str:
    return f"{TOKEN_STEP_PREFIX}{name}"


async def token(
    ctx: RunContext,
    name: str,
    *,
    ttl: timedelta,
    user_id: str | None,
    role: str | None,
) -> str:
    if ttl <= timedelta(0) or ttl > tokens.MAX_TOKEN_TTL:
        raise ValueError(f"token ttl must be positive and at most {tokens.MAX_TOKEN_TTL}")
    run_id = ctx.run.id
    seq, stored = ctx.next_call(token_step_name(name), StepKind.TOKEN)
    row = await tokens.get_token(ctx.db, run_id, name)
    if row is not None:
        await _reconcile_binding(ctx, row, user_id, role)
    if stored is not None and row is not None:
        await ctx.db.commit()  # end the read
        return tokens.mint(run_id, name, row.nonce)
    expires_at = ctx.now() + ttl
    # A pre-created claim may already have a stricter expiry; record the effective one.
    effective_expires_at = min(row.expires_at, expires_at) if row is not None else expires_at
    if stored is None:
        await ctx.record(
            seq,
            token_step_name(name),
            StepKind.TOKEN,
            StepStatus.COMPLETED,
            output={
                "expires_at": effective_expires_at.isoformat(),
                "user_id": user_id,
                "role": role,
            },
        )
    elif not await store.touch(ctx.db, run_id, ctx.fence):
        await ctx.commit(False)
    if row is None:  # first call, or the row went with a replay-from
        raw = await tokens.create_token(
            ctx.db, run_id, name, expires_at=expires_at, user_id=user_id, role=role
        )
    else:  # pre-created by a claim at start (now carrying this call's binding)
        # The stricter expiry wins: the claim's default, or this call's ttl.
        # The step row written above took the run's lock, fenced.
        await tokens.tighten(ctx.db, row.id, expires_at)
        raw = tokens.mint(run_id, name, row.nonce)
    await ctx.commit(True)
    return raw


async def _reconcile_binding(
    ctx: RunContext, row: tokens.TokenRow, user_id: str | None, role: str | None
) -> None:
    """A binding asked for by ``run.token`` is never dropped.

    An unbound, unconsumed claim takes the binding. A claim already consumed
    (its payload came from whoever held the raw token) or one carrying a
    different binding cannot honour it, so the run fails rather than accept
    an answer from the wrong actor.
    """
    if (row.user_id, row.role) == (user_id, role) or (user_id is None and role is None):
        return
    if row.user_id is None and row.role is None:
        # Take the run's lock (fenced) before the token row's: resume locks in
        # that order, so binding first could deadlock with it on Postgres, and
        # an unfenced bind could come from an advance that lost the run.
        if not await store.touch(ctx.db, ctx.run.id, ctx.fence):
            await ctx.commit(False)
        if await tokens.bind(ctx.db, row.id, user_id=user_id, role=role):
            return
    raise WorkflowError(
        f"token {row.name!r} is bound differently (or already answered) than run.token asks"
    )


def _replayed(name: str, output: Any, model: type[M]) -> M:
    if output.get("timeout"):
        raise WaitTimeout(name)
    return model.model_validate(output["payload"])


async def wait_for(ctx: RunContext, name: str, *, model: type[M], timeout: timedelta | None) -> M:
    seq, stored = ctx.next_call(name, StepKind.WAIT)
    if stored is not None and stored.status == StepStatus.COMPLETED:
        return _replayed(name, stored.output, model)
    if stored is None:
        deadline = ctx.now() + timeout if timeout is not None else None
        row = await tokens.get_token(ctx.db, ctx.run.id, name)
        if row is not None and row.consumed_at is not None:
            return await _deliver(ctx, seq, name, row, None, deadline, model)
        stored = await ctx.record(
            seq,
            name,
            StepKind.WAIT,
            StepStatus.WAITING,
            output={"deadline": deadline.isoformat() if deadline else None},
        )
        if row is None:  # implicit token, so resume_by_name can reach this wait
            await tokens.create_token(
                ctx.db, ctx.run.id, name, expires_at=deadline or tokens.NO_DEADLINE
            )
        await ctx.commit(True)
    raw_deadline = stored.output.get("deadline") if stored.output else None
    deadline = datetime.fromisoformat(raw_deadline) if raw_deadline else None
    return await _settle(ctx, seq, name, stored, deadline, model)


async def _settle(
    ctx: RunContext,
    seq: int,
    name: str,
    stored: StepRecord,
    deadline: datetime | None,
    model: type[M],
) -> M:
    db, run_id = ctx.db, ctx.run.id
    if row := await _answered(db, run_id, name):
        return await _deliver(ctx, seq, name, row, stored, deadline, model)
    if deadline is not None and deadline <= utcnow():
        if not await store.touch(db, run_id, ctx.fence):
            await ctx.commit(False)
        # A close that lost means a resume consumed the token first: it wins.
        if not await tokens.close_token(db, run_id, name) and (
            row := await _answered(db, run_id, name)
        ):
            return await _deliver(ctx, seq, name, row, stored, deadline, model)
        await ctx.record(
            seq,
            name,
            StepKind.WAIT,
            StepStatus.COMPLETED,
            output={"timeout": True},
            existing=stored,
        )
        await ctx.commit(True)
        raise WaitTimeout(name)
    # Park. The status write takes the run's lock first; a resume that read
    # ``running`` before it has committed by now, so its payload is seen here.
    ok = await store.set_status(
        db, run_id, ctx.fence, RunStatus.WAITING.value, wake_at=deadline, attempts=0
    )
    if ok and (row := await _answered(db, run_id, name)):
        await db.rollback()
        return await _deliver(ctx, seq, name, row, stored, deadline, model)
    await ctx.commit(ok)
    token_row = await tokens.get_token(db, run_id, name)
    if token_row is not None and (token_row.user_id is not None or token_row.role is not None):
        await notify_approval_requested(
            db,
            tenant_id=ctx.run.tenant_id,
            run_id=run_id,
            run_name=ctx.run.name,
            wait_name=name,
            token_id=token_row.id,
            user_id=token_row.user_id,
            role=token_row.role,
        )
    await db.commit()
    raise Suspend


async def _answered(db: Any, run_id: str, name: str) -> tokens.TokenRow | None:
    """The token's row, only once a resume has consumed it."""
    row = await tokens.get_token(db, run_id, name)
    return row if row is not None and row.consumed_at is not None else None


async def _deliver(
    ctx: RunContext,
    seq: int,
    name: str,
    row: tokens.TokenRow,
    stored: StepRecord | None,
    deadline: datetime | None,
    model: type[M],
) -> M:
    try:
        value = model.model_validate(row.payload)
    except ValidationError as exc:
        stored = await _reject(ctx, seq, name, row, stored, deadline, exc)
        return await _settle(ctx, seq, name, stored, deadline, model)
    await ctx.record(
        seq,
        name,
        StepKind.WAIT,
        StepStatus.COMPLETED,
        output={"payload": row.payload},
        existing=stored,
    )
    await ctx.commit(True)
    return value


def _summary(exc: ValidationError) -> str:
    """Where and why the payload failed; never the payload's own values."""
    parts = (
        f"{'.'.join(map(str, e['loc'])) or '(root)'}: {e['msg']}"
        for e in exc.errors(include_url=False, include_input=False, include_context=False)
    )
    return "; ".join(parts)[:MAX_REJECTED_LEN]


async def _reject(
    ctx: RunContext,
    seq: int,
    name: str,
    row: tokens.TokenRow,
    stored: StepRecord | None,
    deadline: datetime | None,
    exc: ValidationError,
) -> StepRecord:
    """Refuse a payload ``model`` cannot parse: reopen the token and keep waiting."""
    output = {"deadline": deadline.isoformat() if deadline else None, "rejected": _summary(exc)}
    # The step write is fenced and takes the run's lock before the token's.
    stored = await ctx.record(
        seq, name, StepKind.WAIT, StepStatus.WAITING, output=output, existing=stored
    )
    await tokens.reopen(ctx.db, row.id)
    await ctx.commit(True)
    logger.warning(
        "workflows: run %s wait %r rejected a payload (%d validation errors); waiting again",
        ctx.run.id,
        name,
        exc.error_count(),
    )
    return stored
