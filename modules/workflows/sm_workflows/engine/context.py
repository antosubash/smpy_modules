"""``RunContext``: the ``Run`` a workflow function receives during one advance.

Every call (step, sleep, token, wait) takes the next ``seq``. A recorded row
at that ``seq`` is replayed (and must have the same name and kind); otherwise
the call executes and its row is written and committed on its own, fenced.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from simple_module_core.runtime.datetimes import utcnow

from sm_workflows.contracts.serialization import dump_json
from sm_workflows.contracts.types import (
    DEFAULT_BACKOFF,
    DEFAULT_RETRIES,
    DEFAULT_TOKEN_TTL,
    M,
    WorkflowError,
)
from sm_workflows.core.status import ErrorCode, RunStatus, StepKind, StepStatus
from sm_workflows.engine import store, waits
from sm_workflows.engine.dispatch import countdown_until, schedule_advance
from sm_workflows.engine.suspend import FenceLost, ReplayMismatch, RunFailed, Suspend

if TYPE_CHECKING:
    from simple_module_core.runtime.leases import Lease
    from sqlalchemy.ext.asyncio import AsyncSession

    from sm_workflows.engine.store import RunSnapshot, StepRecord

__all__ = ["RunContext"]


class RunContext:
    """Implements :class:`sm_workflows.contracts.Run` for one advance."""

    def __init__(
        self,
        db: AsyncSession,
        run: RunSnapshot,
        fence: int,
        now: datetime,
        steps: list[StepRecord],
        held: Lease | None = None,
    ) -> None:
        self.db = db
        self.run = run
        self.fence = fence
        self._now = now
        self._steps = {s.seq: s for s in steps}
        self._names: set[str] = set()
        self._cursor = 0
        self._held = held
        self.progressed = False

    # -- the Run protocol's properties ---------------------------------------

    @property
    def id(self) -> str:
        return self.run.id

    @property
    def tenant_id(self) -> str:
        return self.run.tenant_id

    @property
    def initiator_user_id(self) -> str | None:
        return self.run.initiator_user_id

    def now(self) -> datetime:
        """When this advance started (stored as the run's ``heartbeat_at``)."""
        return self._now

    # -- replay bookkeeping ---------------------------------------------------

    def next_call(self, name: str, kind: StepKind) -> tuple[int, StepRecord | None]:
        """The ``seq`` of this call and its recorded row, if any.

        Raises :class:`ReplayMismatch` when the recorded row is another call.
        """
        if not name:
            raise WorkflowError("a step name is required")
        if name in self._names:
            raise WorkflowError(f"step name {name!r} is used twice in one run")
        self._names.add(name)
        seq = self._cursor
        self._cursor += 1
        stored = self._steps.get(seq)
        if stored is not None and (stored.name, stored.kind) != (name, kind.value):
            raise ReplayMismatch(seq, (stored.name, stored.kind), (name, kind.value))
        return seq, stored

    async def commit(self, ok: object) -> None:
        """Commit a fenced write, or roll it back and give the run up."""
        if not ok:
            await self.db.rollback()
            raise FenceLost
        await self.db.commit()
        if self._held is not None:
            await self._held.refresh()

    async def record(
        self,
        seq: int,
        name: str,
        kind: StepKind,
        status: StepStatus,
        *,
        output: Any = None,
        error: str | None = None,
        attempts: int = 1,
        existing: StepRecord | None = None,
    ) -> StepRecord:
        """Write a step row (not committed); :class:`FenceLost` if not ours."""
        written = await store.write_step(
            self.db,
            self.run.id,
            self.fence,
            seq=seq,
            name=name,
            kind=kind,
            status=status,
            output=output,
            error=error,
            attempts=attempts,
            existing=existing,
        )
        if written is None:
            await self.db.rollback()
            raise FenceLost
        self._steps[seq] = written
        if status is StepStatus.COMPLETED:
            self.progressed = True
        return written

    async def park(self, status: RunStatus, wake_at: datetime | None) -> None:
        """Set ``status`` (``sleeping``/``waiting``), schedule a short wake-up,
        commit, and raise :class:`Suspend`."""
        ok = await store.set_status(
            self.db, self.run.id, self.fence, status.value, wake_at=wake_at, attempts=0
        )
        if ok and wake_at is not None and status is RunStatus.SLEEPING:
            countdown = countdown_until(wake_at, utcnow())
            if countdown is not None:
                schedule_advance(self.db, self.run.id, self.run.tenant_id, countdown=countdown)
        await self.commit(ok)
        raise Suspend

    # -- step and sleep -------------------------------------------------------

    async def step(
        self,
        name: str,
        fn: Callable[[], Any] | Callable[[], Awaitable[Any]],
        *,
        retries: int = DEFAULT_RETRIES,
        backoff: timedelta = DEFAULT_BACKOFF,
    ) -> Any:
        seq, stored = self.next_call(name, StepKind.STEP)
        if stored is not None and stored.status == StepStatus.COMPLETED:
            return stored.output
        attempt = (stored.attempts if stored is not None else 0) + 1
        try:
            value = fn()
            if inspect.isawaitable(value):
                value = await value
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            await self.record(
                seq,
                name,
                StepKind.STEP,
                StepStatus.FAILED,
                error=message,
                attempts=attempt,
                existing=stored,
            )
            if attempt < max(1, retries):
                await self.park(RunStatus.SLEEPING, utcnow() + backoff * 2 ** (attempt - 1))
            raise RunFailed(ErrorCode.STEP_FAILED, message, step=name) from exc
        try:
            output = dump_json(value)
        except WorkflowError as exc:
            await self.record(
                seq,
                name,
                StepKind.STEP,
                StepStatus.FAILED,
                error=str(exc),
                attempts=attempt,
                existing=stored,
            )
            raise RunFailed(ErrorCode.STEP_FAILED, str(exc), step=name) from exc
        await self.record(
            seq,
            name,
            StepKind.STEP,
            StepStatus.COMPLETED,
            output=output,
            attempts=attempt,
            existing=stored,
        )
        await self.commit(True)
        return output

    async def sleep(self, name: str, delta: timedelta) -> None:
        seq, stored = self.next_call(name, StepKind.SLEEP)
        if stored is None:
            wake_at = self._now + delta
            await self.record(
                seq,
                name,
                StepKind.SLEEP,
                StepStatus.COMPLETED,
                output={"wake_at": wake_at.isoformat()},
            )
        else:
            wake_at = datetime.fromisoformat(stored.output["wake_at"])
        if wake_at <= self._now:
            if stored is None:
                await self.commit(True)
            return
        await self.park(RunStatus.SLEEPING, wake_at)

    # -- tokens and waits (sm_workflows.engine.waits) -------------------------

    async def token(
        self,
        name: str,
        *,
        ttl: timedelta = DEFAULT_TOKEN_TTL,
        user_id: str | None = None,
        role: str | None = None,
    ) -> str:
        return await waits.token(self, name, ttl=ttl, user_id=user_id, role=role)

    async def wait_for(self, name: str, *, model: type[M], timeout: timedelta | None = None) -> M:
        return await waits.wait_for(self, name, model=model, timeout=timeout)
