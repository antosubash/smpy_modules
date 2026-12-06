"""The admin pages: props, paging, counts, permission and tenant scoping."""

from __future__ import annotations

from datetime import timedelta

import pytest
from simple_module_core.runtime.datetimes import utcnow
from sm_workflows.core import constants as c
from sm_workflows.core.status import RunStatus
from sm_workflows.core.tenancy import tenant_scope

from tests.engine.support import Empty, define, insert_run
from tests.web.support import ADMIN, INERTIA, RESUMER, VIEWER, as_user

RUNS = c.ADMIN_VIEW_PREFIX
LIST = f"{RUNS}/"
STATUSES = {s.value for s in RunStatus}


async def _noop(run, data: Empty) -> None:
    return None


async def _page(client, url: str, headers: dict, **params):
    response = await client.get(url, headers=headers | INERTIA, params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    return body["component"], body["props"]


async def test_viewer_sees_runs_list(client, sf):
    define("t.a", _noop)
    run_id = await insert_run(sf, "t.a", initiator_user_id="u-9")
    component, props = await _page(client, LIST, VIEWER)
    assert component == c.PAGE_RUNS
    assert [r["id"] for r in props["runs"]] == [run_id]
    row = props["runs"][0]
    assert row["name"] == "t.a"
    assert row["status"] == RunStatus.PENDING
    assert row["initiator_user_id"] == "u-9"
    assert row["stuck"] is False
    assert set(props["counts"]) == STATUSES | {"stuck"}
    assert props["counts"][RunStatus.PENDING] == 1
    assert props["definitions"] == ["t.a"]
    assert (props["page"], props["pages"], props["total"]) == (1, 1, 1)
    assert props["filters"] == {"status": None, "name": None}
    assert props["can"] == {"manage": False, "startDemo": False}


async def test_counts_include_stuck_and_filters_apply(client, sf, clock):
    clock.freeze()
    old = utcnow() - timedelta(minutes=20)
    stuck = await insert_run(sf, "t.a", status=RunStatus.RUNNING, heartbeat_at=old)
    await insert_run(sf, "t.a", status=RunStatus.RUNNING, heartbeat_at=utcnow())
    await insert_run(sf, "t.b", status=RunStatus.FAILED)

    _, props = await _page(client, LIST, VIEWER)
    assert props["counts"][RunStatus.RUNNING] == 2
    assert props["counts"]["stuck"] == 1
    assert props["counts"][RunStatus.FAILED] == 1
    assert {r["id"]: r["stuck"] for r in props["runs"]}[stuck] is True

    _, props = await _page(client, LIST, VIEWER, status="failed")
    assert [r["name"] for r in props["runs"]] == ["t.b"]
    assert props["filters"] == {"status": "failed", "name": None}
    # Counts describe the whole tenant, whatever the filter.
    assert props["counts"][RunStatus.RUNNING] == 2

    _, props = await _page(client, LIST, VIEWER, status="stuck")
    assert [r["id"] for r in props["runs"]] == [stuck]

    _, props = await _page(client, LIST, VIEWER, name="t.b")
    assert [r["name"] for r in props["runs"]] == ["t.b"]

    _, props = await _page(client, LIST, VIEWER, status="bogus")
    assert props["filters"]["status"] is None
    assert len(props["runs"]) == 3


async def test_runs_page_size_25(client, sf):
    for _ in range(27):
        await insert_run(sf, "t.a")
    _, first = await _page(client, LIST, VIEWER)
    assert (len(first["runs"]), first["page"], first["pages"], first["total"]) == (25, 1, 2, 27)
    _, second = await _page(client, LIST, VIEWER, page=2)
    assert (len(second["runs"]), second["page"]) == (2, 2)
    assert not {r["id"] for r in first["runs"]} & {r["id"] for r in second["runs"]}


async def test_start_demo_flag_needs_manage_and_definition(client):
    _, props = await _page(client, LIST, ADMIN)
    assert props["can"] == {"manage": True, "startDemo": False}
    define(c.DEMO_WORKFLOW, _noop)
    _, props = await _page(client, LIST, ADMIN)
    assert props["can"] == {"manage": True, "startDemo": True}
    _, props = await _page(client, LIST, VIEWER)
    assert props["can"]["startDemo"] is False


async def test_viewer_sees_run_detail_without_token_secrets(client, waiting_run):
    component, props = await _page(client, f"{RUNS}/{waiting_run}", VIEWER)
    assert component == c.PAGE_RUN
    run = props["run"]
    assert (run["id"], run["status"], run["name"]) == (waiting_run, RunStatus.WAITING, "t.approval")
    assert {"input", "output", "error", "wake_at", "correlation_id"} <= set(run)
    assert [s["name"] for s in props["steps"]][-1] == "approve"
    step = props["steps"][0]
    assert {"seq", "name", "kind", "status", "attempts", "duration_ms", "output"} <= set(step)
    waits = {w["name"]: w for w in props["waits"]}
    assert set(waits) == {"approve", "mine"}
    assert waits["approve"]["role"] == "admin"
    assert waits["mine"]["user_id"] == "u-1"
    for wait in props["waits"]:
        assert "token_hash" not in wait and "nonce" not in wait
        assert set(wait) == {
            "name",
            "user_id",
            "user_name",
            "role",
            "expires_at",
            "consumed_at",
            "created_at",
            "expired",
        }
    assert props["can"] == {"manage": False, "resume": {"approve": False, "mine": False}}


async def test_resume_flags_follow_actor_binding(client, waiting_run):
    _, props = await _page(client, f"{RUNS}/{waiting_run}", ADMIN)
    assert props["can"] == {"manage": True, "resume": {"approve": True, "mine": False}}
    _, props = await _page(client, f"{RUNS}/{waiting_run}", RESUMER)
    assert props["can"]["resume"] == {"approve": False, "mine": False}
    owner = as_user("u-1", c.PERM_VIEW, c.PERM_RESUME)
    _, props = await _page(client, f"{RUNS}/{waiting_run}", owner)
    assert props["can"]["resume"] == {"approve": False, "mine": True}


async def test_views_need_view_permission(client, waiting_run):
    stranger = as_user("x") | INERTIA
    assert (await client.get(LIST, headers=stranger)).status_code == 403
    assert (await client.get(f"{RUNS}/{waiting_run}", headers=stranger)).status_code == 403
    assert (await client.get(LIST, headers=INERTIA)).status_code == 401


async def test_unknown_run_is_404(client):
    response = await client.get(f"{RUNS}/{'0' * 32}", headers=VIEWER | INERTIA)
    assert response.status_code == 404


@pytest.mark.unbound_tenant
async def test_other_tenants_run_is_404(client, sf):
    with tenant_scope("other"):
        run_id = await insert_run(sf, "t.a")
    assert (await client.get(f"{RUNS}/{run_id}", headers=VIEWER | INERTIA)).status_code == 404
    _, props = await _page(client, LIST, VIEWER)
    assert props["runs"] == []
    assert props["counts"][RunStatus.PENDING] == 0


def test_wait_row_reports_no_deadline_as_null():
    from datetime import UTC, datetime

    from sm_workflows.engine.tokens import NO_DEADLINE
    from sm_workflows.models import WorkflowToken
    from sm_workflows.web.serializers import wait_row

    now = datetime(2026, 12, 4, tzinfo=UTC)
    token = WorkflowToken(
        run_id="r", name="ok", token_hash="h", nonce="n", expires_at=NO_DEADLINE, created_at=now
    )
    row = wait_row(token, now=now)
    assert (row["expires_at"], row["expired"]) == (None, False)
