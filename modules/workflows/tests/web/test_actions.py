"""The admin JSON actions: permission, CSRF, tenant scope and their effect."""

from __future__ import annotations

import pytest
from sm_workflows.core import constants as c
from sm_workflows.core.status import RunStatus
from sm_workflows.core.tenancy import tenant_scope
from sm_workflows.engine import AdvanceOutcome, advance_run

from tests.api.support import Decision, start
from tests.engine.support import Counter, Empty, define, insert_run, load, steps
from tests.web.support import ADMIN, INERTIA, RESUMER, VIEWER, as_user

API = f"{c.ROUTE_PREFIX_API}/runs"


def _url(run_id: str, action: str) -> str:
    return f"{API}/{run_id}/{action}"


async def test_viewer_gets_403_on_cancel(client, waiting_run, sf):
    response = await client.post(_url(waiting_run, "cancel"), headers=VIEWER)
    assert response.status_code == 403
    assert (await load(sf, waiting_run)).status == RunStatus.WAITING


async def test_admin_cancel(client, waiting_run, sf):
    response = await client.post(_url(waiting_run, "cancel"), headers=ADMIN)
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "status": RunStatus.CANCELLED}
    assert (await load(sf, waiting_run)).status == RunStatus.CANCELLED
    again = await client.post(_url(waiting_run, "cancel"), headers=ADMIN)
    assert again.status_code == 409


async def test_admin_retry_and_replay(client, sf, dispatched):
    count = Counter()
    calls: list[int] = []

    def flaky() -> str:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("down")
        return "up"

    async def flow(run, data: Empty) -> str:
        await run.step("a", count("a"))
        return await run.step("b", flaky, retries=1)

    define("t.flaky", flow)
    run_id = await insert_run(sf, "t.flaky")
    assert await advance_run(sf, run_id) is AdvanceOutcome.FAILED

    response = await client.post(_url(run_id, "retry"), headers=ADMIN)
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "status": RunStatus.PENDING}
    dispatched.assert_enqueued(c.TASK_ADVANCE, args=[run_id])
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert (await client.post(_url(run_id, "retry"), headers=ADMIN)).status_code == 409

    response = await client.post(_url(run_id, "replay"), headers=ADMIN, json={"seq": 1})
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "status": RunStatus.PENDING}
    assert [s.name for s in await steps(sf, run_id)] == ["a"]
    bad = await client.post(_url(run_id, "replay"), headers=ADMIN, json={"seq": -1})
    assert bad.status_code == 422
    assert (
        await client.post(_url(run_id, "replay"), headers=VIEWER, json={"seq": 0})
    ).status_code == 403


async def test_resume_by_bound_role(client, waiting_run, sf):
    body = {"approved": True, "note": "ok"}
    response = await client.post(
        _url(waiting_run, "waits/approve/resume"), headers=ADMIN, json=body
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"result": "delivered"}
    assert await advance_run(sf, waiting_run) is AdvanceOutcome.COMPLETED
    assert (await load(sf, waiting_run)).output == {"approved": True, "note": "ok"}


async def test_resume_note_is_capped_at_max_note_len(client, waiting_run):
    url = _url(waiting_run, "waits/approve/resume")
    body = {"approved": True, "note": "x" * c.MAX_NOTE_LEN}
    assert (await client.post(url, headers=ADMIN, json=body)).status_code == 200
    body["note"] += "x"
    assert (await client.post(url, headers=ADMIN, json=body)).status_code == 422


async def test_resume_approved_must_be_a_real_boolean(client, waiting_run):
    url = _url(waiting_run, "waits/approve/resume")
    for approved in ("yes", "true", 1):
        body = {"approved": approved, "note": ""}
        assert (await client.post(url, headers=ADMIN, json=body)).status_code == 422


async def test_resume_wrong_role_is_not_found(client, waiting_run, sf):
    body = {"approved": True, "note": ""}
    url = _url(waiting_run, "waits/approve/resume")
    response = await client.post(url, headers=RESUMER, json=body)
    assert response.status_code == 200, response.text
    assert response.json() == {"result": "not_found"}
    assert (await load(sf, waiting_run)).status == RunStatus.WAITING
    # The admin role without ``workflows.resume`` is refused at the door.
    no_perm = as_user("admin-2", c.PERM_VIEW, c.PERM_MANAGE, roles=("admin",))
    assert (await client.post(url, headers=no_perm, json=body)).status_code == 403


async def test_resume_bound_user(client, waiting_run):
    body = {"approved": False, "note": ""}
    url = _url(waiting_run, "waits/mine/resume")
    owner = as_user("u-1", c.PERM_VIEW, c.PERM_RESUME)
    assert (await client.post(url, headers=ADMIN, json=body)).json() == {"result": "not_found"}
    assert (await client.post(url, headers=owner, json=body)).json() == {"result": "delivered"}
    assert (await client.post(url, headers=owner, json=body)).json() == {"result": "not_found"}


async def test_resume_before_the_wait_is_pending(client, sf):
    async def flow(run, data: Empty) -> bool:
        return (await run.wait_for("pay", model=Decision)).approved

    define("t.claim", flow)
    run_id = (await start(sf, "t.claim", claims=("pay",))).run_id
    url = _url(run_id, "waits/pay/resume")
    response = await client.post(url, headers=ADMIN, json={"approved": True, "note": ""})
    assert response.json() == {"result": "pending"}
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, run_id)).output is True


async def test_writes_need_csrf(csrf_client, waiting_run, sf):
    refused = await csrf_client.post(_url(waiting_run, "cancel"), headers=ADMIN)
    assert refused.status_code == 403
    assert (await load(sf, waiting_run)).status == RunStatus.WAITING
    token = (await csrf_client.get("/token")).json()["token"]
    ok = await csrf_client.post(
        _url(waiting_run, "cancel"), headers={**ADMIN, "X-CSRF-Token": token}
    )
    assert ok.status_code == 200, ok.text


@pytest.mark.unbound_tenant
async def test_other_tenants_run_is_404(client, sf):
    with tenant_scope("other"):
        run_id = await insert_run(sf, "t.a")
    for action in ("cancel", "retry"):
        assert (await client.post(_url(run_id, action), headers=ADMIN)).status_code == 404
    replay = await client.post(_url(run_id, "replay"), headers=ADMIN, json={"seq": 0})
    assert replay.status_code == 404
    with tenant_scope("other"):
        assert (await load(sf, run_id)).status == RunStatus.PENDING


async def test_runs_json_api(client, waiting_run):
    listed = await client.get(API, headers=VIEWER)
    assert listed.status_code == 200, listed.text
    assert [r["id"] for r in listed.json()["runs"]] == [waiting_run]
    detail = await client.get(f"{API}/{waiting_run}", headers=VIEWER)
    assert detail.status_code == 200
    assert detail.json()["run"]["id"] == waiting_run
    assert (await client.get(API, headers=as_user("x"))).status_code == 403


async def test_demo_start(client, sf, dispatched):
    url = f"{c.ROUTE_PREFIX_API}/demo/start"
    assert (await client.post(url, headers=ADMIN)).status_code == 404

    async def demo(run, data: Empty) -> str:
        return "done"

    define(c.DEMO_WORKFLOW, demo)
    assert (await client.post(url, headers=VIEWER)).status_code == 403
    response = await client.post(url, headers=ADMIN)
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    run = await load(sf, run_id)
    assert (run.name, run.initiator_user_id) == (c.DEMO_WORKFLOW, "admin-1")
    dispatched.assert_enqueued(c.TASK_ADVANCE, args=[run_id])
    assert response.json()["created"] is True
    path = response.json()["approval_path"]
    assert path.startswith(f"{c.APPROVE_VIEW_PATH}?{c.TOKEN_QUERY}=")


async def test_demo_start_link_opens_a_valid_approval_page_for_an_admin(client, sf, dispatched):
    async def demo(run, data: Empty) -> str:
        await run.token(c.DEMO_APPROVAL_WAIT, role="admin")
        await run.wait_for(c.DEMO_APPROVAL_WAIT, model=Decision)
        return "done"

    define(c.DEMO_WORKFLOW, demo)
    started = await client.post(f"{c.ROUTE_PREFIX_API}/demo/start", headers=ADMIN)
    path = started.json()["approval_path"]
    run_id = started.json()["run_id"]
    assert await advance_run(sf, run_id) is AdvanceOutcome.PROGRESSED
    page = await client.get(path, headers=ADMIN | INERTIA)
    assert page.status_code == 200, page.text
    assert page.json()["component"] == c.PAGE_APPROVE
    props = page.json()["props"]
    assert props["valid"] is True
    assert props["wait"]["binding"] == {"user": False, "role": "admin"}
    # The claim took the binding: a user without the role sees "no longer valid".
    other = await client.get(path, headers=as_user("e-1", roles=("editor",)) | INERTIA)
    assert other.json()["props"]["valid"] is False
