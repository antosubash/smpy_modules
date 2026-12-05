"""The public shapes of the workflows API: the ``Run`` a workflow receives,
the results of starting and resuming, and the exceptions a workflow sees."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

M = TypeVar("M", bound=BaseModel)

DEFAULT_RETRIES = 3
DEFAULT_BACKOFF = timedelta(seconds=30)
DEFAULT_TOKEN_TTL = timedelta(days=3)


class WorkflowError(Exception):
    """A workflow could not be defined, started or recorded (for example a step
    returned a value that is not JSON)."""


class WaitTimeout(Exception):  # noqa: N818 - the name the spec and callers use
    """``run.wait_for(name, timeout=...)`` passed its timeout with no payload.

    Raised inside the workflow function, which may catch it."""

    def __init__(self, name: str) -> None:
        super().__init__(f"wait {name!r} timed out")
        self.name = name


@runtime_checkable
class Run(Protocol):
    """What a workflow function receives as its first argument.

    Every call takes an explicit ``name``, unique within the run: replay
    matches the n-th call by name and kind against what was recorded.
    """

    @property
    def id(self) -> str: ...

    @property
    def tenant_id(self) -> str: ...

    @property
    def initiator_user_id(self) -> str | None: ...

    async def step(
        self,
        name: str,
        fn: Callable[[], Any] | Callable[[], Awaitable[Any]],
        *,
        retries: int = DEFAULT_RETRIES,
        backoff: timedelta = DEFAULT_BACKOFF,
    ) -> Any:
        """Run ``fn`` (sync or async) once and record its JSON result; on
        replay return the recorded result without calling ``fn``."""
        ...

    async def sleep(self, name: str, delta: timedelta) -> None:
        """Suspend the run for ``delta`` without holding a worker."""
        ...

    async def token(
        self,
        name: str,
        *,
        ttl: timedelta = DEFAULT_TOKEN_TTL,
        user_id: str | None = None,
        role: str | None = None,
    ) -> str:
        """A single-use resume token for the wait ``name``; the same string on replay."""
        ...

    async def wait_for(self, name: str, *, model: type[M], timeout: timedelta | None = None) -> M:
        """The payload delivered for ``name``, validated by ``model``; raises
        :class:`WaitTimeout` once ``timeout`` passes without one."""
        ...

    def now(self) -> datetime:
        """The current time, constant within one advance."""
        ...


@dataclass(frozen=True)
class Delivered:
    """The run was waiting on this token's name; an advance is enqueued."""

    run_id: str


@dataclass(frozen=True)
class Pending:
    """The payload is buffered until the run reaches ``wait_for``."""

    run_id: str


@dataclass(frozen=True)
class NotFound:
    """Unknown, expired, consumed, another tenant's, or the wrong actor: one
    answer for all, so resume cannot be used as an oracle."""


ResumeResult = Delivered | Pending | NotFound


@dataclass(frozen=True)
class Started:
    """The run a start created, or the active one its ``key`` already names
    (``created=False``, ``tokens`` empty)."""

    run_id: str
    created: bool
    tokens: dict[str, str] = field(default_factory=dict)
