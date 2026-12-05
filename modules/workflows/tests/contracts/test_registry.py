"""The definition registry: the decorator, name rules and entry-point discovery."""

from __future__ import annotations

import importlib.metadata
import logging
from dataclasses import FrozenInstanceError
from typing import Any

import pytest
import sm_workflows.contracts as contracts
from pydantic import BaseModel
from sm_workflows.contracts import (
    Run,
    WorkflowDef,
    _reset_registry,
    discover_definitions,
    get_definition,
    list_definitions,
    workflow,
)
from sm_workflows.core import constants


class Order(BaseModel):
    order_id: str


@pytest.fixture(autouse=True)
def _clean_registry():
    _reset_registry()
    yield
    _reset_registry()


async def _flow(run: Run, data: Order) -> dict:
    return {"id": data.order_id}


async def _flow_v1(run: Run, data: Order) -> dict:
    return {}


def test_decorator_registers_and_infers_input_model():
    decorated = workflow("orders.fulfil", version=2, previous_versions={1: _flow_v1})(_flow)
    assert decorated is _flow
    definition = get_definition("orders.fulfil")
    assert isinstance(definition, WorkflowDef)
    assert definition.name == "orders.fulfil"
    assert definition.version == 2
    assert definition.fn is _flow
    assert definition.input_model is Order
    assert definition.previous_versions == {1: _flow_v1}
    assert list_definitions() == (definition,)
    with pytest.raises(FrozenInstanceError):
        definition.version = 3  # type: ignore[misc]


def test_unknown_definition_is_none():
    assert get_definition("nope.nope") is None


@pytest.mark.parametrize(
    "name",
    ["", "ab", "Orders.fulfil", "1orders", "orders.", "orders fulfil", "a" * 65, "orders/x"],
)
def test_invalid_name_raises(name):
    with pytest.raises(ValueError, match="workflow name"):
        workflow(name, version=1)(_flow)


def test_duplicate_name_with_another_fn_raises():
    workflow("orders.fulfil", version=1)(_flow)
    workflow("orders.fulfil", version=1)(_flow)  # the same function again is a no-op
    with pytest.raises(ValueError, match="already registered"):
        workflow("orders.fulfil", version=1)(_flow_v1)


def test_input_annotation_must_be_a_model():
    async def bad(run: Run, data: dict) -> None:
        return None

    with pytest.raises(TypeError, match="BaseModel"):
        workflow("orders.bad", version=1)(bad)


def test_version_must_be_positive_and_not_previous():
    with pytest.raises(ValueError, match="version"):
        workflow("orders.fulfil", version=0)(_flow)
    with pytest.raises(ValueError, match="previous_versions"):
        workflow("orders.fulfil", version=1, previous_versions={1: _flow_v1})(_flow)


class _FakeEntryPoint:
    def __init__(self, name: str, target: Any) -> None:
        self.name = name
        self._target = target
        self.loads = 0

    def load(self) -> Any:
        self.loads += 1
        return self._target()


def test_discovery_loads_entry_points_once(monkeypatch, caplog):
    def _register() -> None:
        workflow("orders.discovered", version=1)(_flow)

    def _broken() -> None:
        raise RuntimeError("boom")

    good = _FakeEntryPoint("good", _register)
    bad = _FakeEntryPoint("bad", _broken)
    groups: list[str] = []

    def fake_entry_points(*, group: str):
        groups.append(group)
        return [bad, good]

    monkeypatch.setattr(importlib.metadata, "entry_points", fake_entry_points)
    with caplog.at_level(logging.WARNING):
        discover_definitions()
        discover_definitions()
    assert groups == [constants.ENTRY_POINT_GROUP]
    assert good.loads == 1
    assert get_definition("orders.discovered") is not None
    assert "bad" in caplog.text


def test_contracts_reexport_the_public_names():
    for name in (
        "workflow",
        "WorkflowDef",
        "get_definition",
        "list_definitions",
        "discover_definitions",
        "_reset_registry",
        "Delivered",
        "Pending",
        "NotFound",
        "ResumeResult",
        "Started",
        "WaitTimeout",
        "WorkflowError",
        "Run",
        "dump_json",
        "load_json",
        "start_workflow",
        "resume",
        "resume_by_name",
        "cancel",
    ):
        assert hasattr(contracts, name), name


def test_result_types():
    assert contracts.Delivered("r1") == contracts.Delivered(run_id="r1")
    assert contracts.Pending("r1").run_id == "r1"
    assert contracts.NotFound() == contracts.NotFound()
    started = contracts.Started(run_id="r1", created=True, tokens={"pay": "raw"})
    assert started.tokens == {"pay": "raw"}
    err = contracts.WaitTimeout("approval")
    assert err.name == "approval"
    assert isinstance(err, Exception)


async def test_api_wrappers_import_lazily(monkeypatch):
    """The contracts wrappers resolve ``sm_workflows.api`` at call time."""
    import sm_workflows.api as api

    calls: list[tuple] = []

    async def fake_cancel(db, run_id):
        calls.append((db, run_id))
        return True

    monkeypatch.setattr(api, "cancel", fake_cancel)
    assert await contracts.cancel("db", "r1") is True
    assert calls == [("db", "r1")]


def test_contracts_import_is_light():
    """Importing the contracts loads neither the models nor the api."""
    import subprocess
    import sys

    code = (
        "import sys, sm_workflows.contracts\n"
        "heavy = [m for m in ('sm_workflows.models', 'sm_workflows.api') if m in sys.modules]\n"
        "assert not heavy, heavy\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
