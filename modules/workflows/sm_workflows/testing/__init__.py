"""Test helpers for code that defines or starts workflows.

``WorkflowTestRunner`` runs real workflows inline on the ``clock`` fixture;
``FakeWorkflows`` (the ``fake_workflows`` fixture) records starts instead.
The fixtures load through the ``sm_workflows`` pytest plugin, registered as a
``pytest11`` entry point.
"""

from __future__ import annotations

from sm_workflows.testing.fake import FakeWorkflows, StartedCall
from sm_workflows.testing.runner import RunNotIdle, WorkflowTestRunner

__all__ = ["FakeWorkflows", "RunNotIdle", "StartedCall", "WorkflowTestRunner"]
