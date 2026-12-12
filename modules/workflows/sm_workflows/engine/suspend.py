"""The engine's control-flow signals.

They derive from ``BaseException`` (like ``asyncio.CancelledError``) so a
workflow's own ``except Exception`` cannot swallow a suspension or a dead
letter: only the engine catches them.
"""

from __future__ import annotations

from typing import Any

from sm_workflows.core.status import ErrorCode


class EngineSignal(BaseException):
    """Base of every signal the engine raises through a workflow function."""


class Suspend(EngineSignal):
    """The run is parked (sleeping, waiting, or backing off a failed step); its
    state is already committed."""

    def __init__(self, *, wait_name: str | None = None, wait_id: str | None = None) -> None:
        super().__init__()
        self.wait_name = wait_name
        self.wait_id = wait_id


class FenceLost(EngineSignal):
    """A fenced write matched no row: another advance (or a cancel) owns the run now."""


class RunFailed(EngineSignal):
    """Dead-letter the run with ``error = {"code", "step", "message"}``."""

    def __init__(self, code: ErrorCode, message: str, *, step: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.step = step
        self.message = message

    def error(self) -> dict[str, Any]:
        return {"code": self.code.value, "step": self.step, "message": self.message}


class ReplayMismatch(RunFailed):
    """The n-th call's name or kind differs from the recorded step ``seq = n``."""

    def __init__(self, seq: int, expected: tuple[str, str], got: tuple[str, str]) -> None:
        super().__init__(
            ErrorCode.REPLAY_MISMATCH,
            f"call #{seq} is {got[1]} {got[0]!r}, "
            f"but the run recorded {expected[1]} {expected[0]!r}",
            step=got[0],
        )
