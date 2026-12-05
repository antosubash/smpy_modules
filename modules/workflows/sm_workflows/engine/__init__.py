"""The replay engine: advance a run under a lease and a fence.

``advance_run`` is what the ``workflows.advance`` task calls;
``schedule_advance`` enqueues it after the caller's commit.
"""

from __future__ import annotations

from sm_workflows.engine.advance import AdvanceOutcome, advance_run
from sm_workflows.engine.context import RunContext
from sm_workflows.engine.dispatch import schedule_advance

__all__ = ["AdvanceOutcome", "RunContext", "advance_run", "schedule_advance"]
