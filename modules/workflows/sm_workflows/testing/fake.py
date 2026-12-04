"""``FakeWorkflows``: record ``start_workflow`` calls instead of starting runs.

For a module that *starts* workflows and wants to test that it does, without
the workflows tables, a worker or the definition itself. The
``fake_workflows`` fixture installs one in place of
``sm_workflows.api.start_workflow`` (which ``sm_workflows.contracts`` calls).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from sm_workflows.contracts.types import Started

__all__ = ["FakeWorkflows", "StartedCall"]


@dataclass(frozen=True)
class StartedCall:
    name: str
    input: dict[str, Any]
    key: str | None = None
    claims: tuple[str, ...] = ()
    initiator_user_id: str | None = None
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)


class FakeWorkflows:
    """Every start is recorded in :attr:`started`; nothing is inserted or sent.

    A start with a ``key`` already used for that name returns the first run
    (``created=False``), as an active keyed run would. Claimed tokens come back
    as ``"fake-token:<run_id>:<claim>"``.
    """

    def __init__(self) -> None:
        self.started: list[StartedCall] = []

    async def start_workflow(
        self,
        db: Any,
        name: str,
        input: BaseModel | dict[str, Any],
        *,
        key: str | None = None,
        claims: Iterable[str] = (),
        initiator_user_id: str | None = None,
    ) -> Started:
        del db
        if key is not None:
            for call in self.started:
                if (call.name, call.key) == (name, key):
                    return Started(run_id=call.run_id, created=False)
        data = input.model_dump(mode="json") if isinstance(input, BaseModel) else dict(input)
        call = StartedCall(name, data, key, tuple(dict.fromkeys(claims)), initiator_user_id)
        self.started.append(call)
        tokens = {claim: f"fake-token:{call.run_id}:{claim}" for claim in call.claims}
        return Started(run_id=call.run_id, created=True, tokens=tokens)

    def calls(self, name: str | None = None) -> list[StartedCall]:
        return [c for c in self.started if name is None or c.name == name]

    def assert_started(
        self,
        name: str,
        *,
        input: BaseModel | dict[str, Any] | None = None,
        count: int | None = None,
    ) -> list[StartedCall]:
        """At least one start of ``name`` (exactly ``count`` when given),
        restricted to those whose input equals ``input`` when given."""
        matches = self.calls(name)
        if input is not None:
            expected = (
                input.model_dump(mode="json") if isinstance(input, BaseModel) else dict(input)
            )
            matches = [c for c in matches if c.input == expected]
        recorded = [(c.name, c.input) for c in self.started]
        if count is None and not matches:
            raise AssertionError(
                f"expected workflow {name!r} to be started (input={input!r}); recorded={recorded!r}"
            )
        if count is not None and len(matches) != count:
            raise AssertionError(
                f"expected workflow {name!r} to be started {count} time(s) "
                f"(input={input!r}), got {len(matches)}; recorded={recorded!r}"
            )
        return matches

    def assert_not_started(self, name: str | None = None) -> None:
        """No start of ``name`` (of any workflow when ``None``)."""
        matches = self.calls(name)
        if matches:
            what = "any workflow" if name is None else f"workflow {name!r}"
            raise AssertionError(
                f"expected {what} not to be started; recorded={[c.name for c in matches]!r}"
            )
