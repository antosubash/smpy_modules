"""The vocabularies stored in the workflows tables: run and step statuses,
step kinds and the dead-letter error codes."""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class RunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SLEEPING = "sleeping"
    WAITING = "waiting"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


ACTIVE: Final[frozenset[RunStatus]] = frozenset(
    {RunStatus.PENDING, RunStatus.RUNNING, RunStatus.SLEEPING, RunStatus.WAITING}
)
"""A run in one of these can still make progress; the rest are terminal."""

ACTIVE_VALUES: Final = tuple(s.value for s in ACTIVE)
"""``ACTIVE`` as stored strings, for ``status IN (...)`` filters."""


class StepKind(StrEnum):
    STEP = "step"
    SLEEP = "sleep"
    WAIT = "wait"
    TOKEN = "token"  # noqa: S105 - a step kind, not a secret


class StepStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    # A ``wait`` row the run reached but that has neither a payload nor a timeout yet.
    WAITING = "waiting"


class ErrorCode(StrEnum):
    """``error.code`` of a ``failed`` (dead-lettered) or ``cancelled`` run."""

    STEP_FAILED = "step_failed"
    REPLAY_MISMATCH = "replay_mismatch"
    VERSION_MISMATCH = "version_mismatch"
    STUCK = "stuck"
    DEFINITION_MISSING = "definition_missing"
    CANCELLED = "cancelled"
