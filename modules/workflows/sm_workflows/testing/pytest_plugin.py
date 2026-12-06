"""pytest plugin (``pytest11`` entry point ``sm_workflows``): workflows fixtures
for any host or module test suite that installs ``simple_module_workflows``.

- ``fake_workflows``: a :class:`~sm_workflows.testing.FakeWorkflows` in place
  of ``start_workflow``.
- ``workflow_runner``: a factory, ``workflow_runner(app_or_session_factory)``,
  that returns a :class:`~sm_workflows.testing.WorkflowTestRunner` on the
  ``clock`` fixture and closes it after the test.

Imports stay inside the fixtures so loading the plugin costs nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from sm_workflows.testing.fake import FakeWorkflows
    from sm_workflows.testing.runner import WorkflowTestRunner


@pytest.fixture
def fake_workflows(monkeypatch: pytest.MonkeyPatch) -> FakeWorkflows:
    from sm_workflows import api
    from sm_workflows.api import start
    from sm_workflows.testing.fake import FakeWorkflows

    fake = FakeWorkflows()
    monkeypatch.setattr(api, "start_workflow", fake.start_workflow)
    monkeypatch.setattr(start, "start_workflow", fake.start_workflow)
    return fake


@pytest.fixture
def workflow_runner(clock: Any) -> Iterator[Callable[..., WorkflowTestRunner]]:
    from sm_workflows.testing.runner import WorkflowTestRunner

    runners: list[WorkflowTestRunner] = []

    def make(source: Any, *, tenant: str | None = None) -> WorkflowTestRunner:
        runner = WorkflowTestRunner(source, clock, tenant=tenant)
        runners.append(runner)
        return runner

    yield make
    for runner in reversed(runners):
        runner.close()
