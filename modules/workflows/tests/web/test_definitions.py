"""The definitions page: registered definitions with the tenant's counts, orphans."""

from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import BaseModel
from simple_module_core.runtime.datetimes import utcnow
from sm_workflows.core import constants as c
from sm_workflows.core.status import RunStatus
from sm_workflows.core.tenancy import tenant_scope

from tests.engine.support import Empty, define, insert_run
from tests.web.support import INERTIA, VIEWER, as_user

URL = c.DEFINITIONS_VIEW_PATH


class Payload(BaseModel):
    x: int = 0


async def _noop(run, data: Empty) -> None:
    return None


async def _payload(run, data: Payload) -> None:
    return None


async def _props(client) -> dict:
    response = await client.get(URL, headers=VIEWER | INERTIA)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["component"] == c.PAGE_DEFINITIONS
    return body["props"]


async def test_counts_stuck_and_zero_run_definitions(client, sf, clock):
    clock.freeze()
    define("t.b", _noop)
    define("t.a", _payload, version=3, previous={1: _payload, 2: _payload})
    define("t.idle", _noop)
    old = utcnow() - timedelta(minutes=20)
    await insert_run(sf, "t.a", status=RunStatus.RUNNING, heartbeat_at=old)
    await insert_run(sf, "t.a", status=RunStatus.RUNNING, heartbeat_at=utcnow())
    await insert_run(sf, "t.a", version=2, status=RunStatus.COMPLETED)
    await insert_run(sf, "t.b", status=RunStatus.PENDING)
    props = await _props(client)
    assert [d["name"] for d in props["definitions"]] == ["t.a", "t.b", "t.idle"]
    a, b, idle = props["definitions"]
    assert (a["version"], a["previous_versions"], a["input_model"]) == (3, [1, 2], "Payload")
    assert a["counts"] == {"running": 2, "completed": 1}
    assert a["stuck"] == 1
    assert a["last_failure"] is None
    assert b["counts"] == {"pending": 1}
    assert (idle["counts"], idle["stuck"]) == ({}, 0)
    assert props["orphans"] == []


async def test_last_failure_is_newest_first_line_truncated(client, sf):
    define("t.a", _noop)
    define("t.b", _noop)
    now = utcnow()
    await insert_run(
        sf,
        "t.a",
        status=RunStatus.FAILED,
        finished_at=now - timedelta(hours=2),
        error={"code": "step_failed", "message": "old"},
    )
    newest = await insert_run(
        sf,
        "t.a",
        status=RunStatus.FAILED,
        finished_at=now - timedelta(hours=1),
        error={"code": "step_failed", "step": "s", "message": "boom\ntraceback " + "x" * 300},
    )
    await insert_run(sf, "t.a", status=RunStatus.RUNNING, error=None)
    props = await _props(client)
    failure = props["definitions"][0]["last_failure"]
    assert failure["run_id"] == newest
    assert failure["message"] == "boom"
    assert failure["at"] is not None
    assert props["definitions"][1]["last_failure"] is None

    long_id = await insert_run(
        sf,
        "t.b",
        status=RunStatus.FAILED,
        finished_at=now,
        error={"code": "step_failed", "message": "y" * 300},
    )
    failure = (await _props(client))["definitions"][1]["last_failure"]
    assert failure["run_id"] == long_id
    assert failure["message"] == "y" * 199 + "…"


async def test_unregistered_names_are_orphans(client, sf):
    define("t.a", _noop)
    await insert_run(sf, "gone.flow", status=RunStatus.FAILED)
    await insert_run(sf, "gone.flow", status=RunStatus.COMPLETED)
    await insert_run(sf, "also.gone", status=RunStatus.PENDING)
    props = await _props(client)
    assert [d["name"] for d in props["definitions"]] == ["t.a"]
    assert props["orphans"] == [
        {"name": "also.gone", "counts": {"pending": 1}, "stuck": 0},
        {"name": "gone.flow", "counts": {"failed": 1, "completed": 1}, "stuck": 0},
    ]


@pytest.mark.unbound_tenant
async def test_other_tenants_runs_are_absent(client, sf):
    define("t.a", _noop)
    with tenant_scope("other"):
        await insert_run(sf, "t.a", status=RunStatus.FAILED, error={"message": "nope"})
        await insert_run(sf, "orphan.x")
    props = await _props(client)
    assert props["definitions"][0]["counts"] == {}
    assert props["definitions"][0]["last_failure"] is None
    assert props["orphans"] == []


async def test_needs_view_permission(client):
    assert (await client.get(URL, headers=as_user("x") | INERTIA)).status_code == 403


async def test_message_is_cut_with_an_ellipsis_only_when_longer(client, sf):
    define("t.a", _noop)
    await insert_run(sf, "t.a", status=RunStatus.FAILED, error={"message": "z" * 200})
    props = await _props(client)
    assert props["definitions"][0]["last_failure"]["message"] == "z" * 200
