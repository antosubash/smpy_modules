"""The approval page: the link helper, the props builder and the routes."""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from simple_module_core.runtime.datetimes import utcnow
from sm_workflows.contracts import Run, approval_path
from sm_workflows.core import constants as c
from sm_workflows.core.status import RunStatus
from sm_workflows.core.tenancy import tenant_scope
from sm_workflows.engine import AdvanceOutcome, advance_run, tokens
from sm_workflows.models import WorkflowRun, WorkflowToken
from sm_workflows.web.approve import approve_props
from sqlalchemy import update
from sqlmodel import col

from tests.api.support import Decision, start
from tests.engine.support import Empty, define, insert_run, load, steps
from tests.web.support import ADMIN, INERTIA, VIEWER, as_user, raw_token
from tests.web.support import principal as support_principal

admin_principal = support_principal("admin-1", roles=("admin",))


async def _props(sf, raw: str | None, principal=None, tenant: str = "default") -> dict:
    async with sf() as db:
        return await approve_props(db, tenant, raw, principal or admin_principal)


def test_approval_path_round_trips_a_token():
    raw = "a+b/c=d-_"
    path = approval_path(raw)
    assert path.startswith(f"{c.APPROVE_VIEW_PATH}?{c.TOKEN_QUERY}=")
    assert parse_qs(urlparse(path).query)[c.TOKEN_QUERY] == [raw]
    assert "+" not in path.split("=", 1)[1]


async def test_props_are_valid_for_a_fresh_token(sf, waiting_run):
    raw = await raw_token(sf, waiting_run)
    props = await _props(sf, raw, support_principal("admin-1", c.PERM_VIEW, roles=("admin",)))
    assert props["valid"] is True
    assert props["ready"] is True
    assert props["token"] == raw
    assert props["wait"]["name"] == "approve"
    assert props["wait"]["binding"] == {"user": False, "role": "admin"}
    assert props["wait"]["expires_at"] is not None
    run = props["run"]
    assert (run["id"], run["name"], run["version"]) == (waiting_run, "t.approval", 1)
    assert set(run) >= {"created_at", "initiator_user_id", "input"}
    assert props["can"] == {"view": True}
    assert (await _props(sf, raw))["can"] == {"view": False}


async def test_unknown_and_empty_tokens_are_invalid(sf, waiting_run):
    for raw in (None, "", "nope", "x" * 5000):
        assert await _props(sf, raw) == {"valid": False}


async def test_wrong_role_and_wrong_user_are_invalid(sf, waiting_run):
    raw = await raw_token(sf, waiting_run)
    assert await _props(sf, raw, support_principal("u", roles=("editor",))) == {"valid": False}
    mine = await raw_token(sf, waiting_run, "mine")
    assert await _props(sf, mine, support_principal("someone", roles=("admin",))) == {
        "valid": False
    }
    assert (await _props(sf, mine, support_principal("u-1", roles=())))["valid"] is True


async def test_expired_and_consumed_tokens_are_invalid(sf, waiting_run):
    raw = await raw_token(sf, waiting_run)
    async with sf() as db:
        await db.execute(
            update(WorkflowToken)
            .where(col(WorkflowToken.run_id) == waiting_run, col(WorkflowToken.name) == "approve")
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        await db.commit()
    assert await _props(sf, raw) == {"valid": False}

    consumed = await raw_token(sf, waiting_run, "mine")
    async with sf() as db:
        await db.execute(
            update(WorkflowToken)
            .where(col(WorkflowToken.run_id) == waiting_run, col(WorkflowToken.name) == "mine")
            .values(consumed_at=utcnow())
        )
        await db.commit()
    assert await _props(sf, consumed, support_principal("u-1", roles=("admin",))) == {
        "valid": False
    }


async def test_cancelled_run_is_invalid(sf, waiting_run):
    raw = await raw_token(sf, waiting_run)
    async with sf() as db:
        await db.execute(
            update(WorkflowRun)
            .where(col(WorkflowRun.id) == waiting_run)
            .values(status=RunStatus.CANCELLED)
        )
        await db.commit()
    assert (await load(sf, waiting_run)).status == RunStatus.CANCELLED
    assert await _props(sf, raw) == {"valid": False}


@pytest.mark.unbound_tenant
async def test_other_tenants_token_is_invalid(sf):
    with tenant_scope("other"):
        run_id = await insert_run(sf, "t.other", status=RunStatus.WAITING)
        async with sf() as db:
            raw = await tokens.create_token(
                db, run_id, "approve", expires_at=utcnow() + timedelta(days=1), role="admin"
            )
            await db.commit()
        assert (await _props(sf, raw, tenant="other"))["valid"] is True
    with tenant_scope("default"):
        assert await _props(sf, raw) == {"valid": False}


APPROVE = c.APPROVE_VIEW_PATH
API = f"{c.ROUTE_PREFIX_API}/approve"
# Signed in, holding neither workflows.view nor workflows.resume, but the bound role.
APPROVER = as_user("approver-1", roles=("admin",))


async def _get(client, raw: str | None, headers: dict):
    params = {} if raw is None else {c.TOKEN_QUERY: raw}
    return await client.get(APPROVE, headers=headers | INERTIA, params=params)


async def test_signed_out_is_401(client, waiting_run, sf):
    raw = await raw_token(sf, waiting_run)
    assert (await _get(client, raw, {})).status_code == 401
    body = {"token": raw, "approved": True, "note": ""}
    assert (await client.post(API, json=body)).status_code == 401
    assert (await load(sf, waiting_run)).status == RunStatus.WAITING


async def test_approver_without_view_opens_the_page_and_answers(client, waiting_run, sf):
    raw = await raw_token(sf, waiting_run)
    response = await _get(client, raw, APPROVER)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["component"] == c.PAGE_APPROVE
    assert body["props"]["valid"] is True
    assert body["props"]["can"] == {"view": False}
    assert response.headers["referrer-policy"] == "same-origin"
    assert "no-store" in response.headers["cache-control"]

    answer = {"token": raw, "approved": True, "note": "fine"}
    posted = await client.post(API, headers=APPROVER, json=answer)
    assert posted.status_code == 200, posted.text
    assert posted.json() == {"result": "delivered"}
    # The same link in a second tab: no longer open, and the run completes once.
    again = await client.post(API, headers=APPROVER, json=answer)
    assert again.json() == {"result": "not_found"}
    assert (await _get(client, raw, APPROVER)).json()["props"]["valid"] is False
    assert await advance_run(sf, waiting_run) is AdvanceOutcome.COMPLETED
    assert (await load(sf, waiting_run)).output == {"approved": True, "note": "fine"}


async def test_wrong_role_sees_invalid_and_post_is_not_found(client, waiting_run, sf):
    raw = await raw_token(sf, waiting_run)
    editor = as_user("e-1", c.PERM_VIEW, c.PERM_RESUME, roles=("editor",))
    response = await _get(client, raw, editor)
    assert response.status_code == 200
    assert response.json()["props"]["valid"] is False
    body = {"token": raw, "approved": True, "note": ""}
    assert (await client.post(API, headers=editor, json=body)).json() == {"result": "not_found"}
    assert (await load(sf, waiting_run)).status == RunStatus.WAITING


async def test_invalid_inputs_are_422_or_invalid(client, waiting_run, sf):
    raw = await raw_token(sf, waiting_run)
    for body in (
        {"token": "", "approved": True},
        {"token": "x" * (c.MAX_TOKEN_LEN + 1), "approved": True},
        {"token": raw, "approved": "yes"},
        {"token": raw, "approved": True, "note": "x" * (c.MAX_NOTE_LEN + 1)},
    ):
        assert (await client.post(API, headers=ADMIN, json=body)).status_code == 422
    too_long = await _get(client, "x" * (c.MAX_TOKEN_LEN + 1), ADMIN)
    assert too_long.status_code == 200
    assert too_long.json()["props"]["valid"] is False
    missing = await _get(client, None, ADMIN)
    assert missing.status_code == 200
    assert missing.json()["props"]["valid"] is False


async def test_limits_accept_exactly_the_maximum(client, waiting_run, sf):
    body = {"token": "x" * c.MAX_TOKEN_LEN, "approved": True, "note": "x" * c.MAX_NOTE_LEN}
    posted = await client.post(API, headers=ADMIN, json=body)
    assert posted.json() == {"result": "not_found"}
    page = await _get(client, "x" * c.MAX_TOKEN_LEN, ADMIN)
    assert page.status_code == 200


async def test_the_run_catch_all_still_answers_404(client):
    response = await client.get(f"{c.ADMIN_VIEW_PREFIX}/nope", headers=VIEWER | INERTIA)
    assert response.status_code == 404


async def _early(run: Run, data: Empty) -> dict:
    await run.sleep("nap", timedelta(hours=1))
    await run.token("gate", role="admin")
    decision = await run.wait_for("gate", model=Decision, timeout=timedelta(hours=1))
    return {"approved": decision.approved}


async def test_before_the_wait_the_page_is_not_ready_and_post_does_not_consume(client, sf, clock):
    clock.freeze()
    define("t.early", _early)
    started = await start(sf, "t.early", claims=["gate"])
    raw = started.tokens["gate"]
    body = {"token": raw, "approved": True, "note": ""}

    # Pending (never advanced), then sleeping: both are "not ready", nothing consumed.
    for stage in ("pending", "sleeping"):
        if stage == "sleeping":
            await advance_run(sf, started.run_id)
            assert (await load(sf, started.run_id)).status == RunStatus.SLEEPING
        props = (await _get(client, raw, APPROVER)).json()["props"]
        assert (props["valid"], props["ready"]) == (True, False)
        assert "run" not in props
        assert "token" not in props
        posted = await client.post(API, headers=APPROVER, json=body)
        assert posted.json() == {"result": "not_ready"}
        async with sf() as db:
            row = await tokens.get_token(db, started.run_id, "gate")
        assert row is not None
        assert row.consumed_at is None

    # The nap ends, the run binds the claim and parks on the wait: now it answers.
    clock.advance(hours=2)
    await advance_run(sf, started.run_id)
    assert (await load(sf, started.run_id)).status == RunStatus.WAITING
    props = (await _get(client, raw, APPROVER)).json()["props"]
    assert props["valid"] is True
    assert props["ready"] is True
    assert (await client.post(API, headers=APPROVER, json=body)).json() == {"result": "delivered"}
    assert await advance_run(sf, started.run_id) is AdvanceOutcome.COMPLETED
    assert (await load(sf, started.run_id)).output == {"approved": True}


async def test_repeated_t_query_param_is_invalid(client, waiting_run, sf):
    raw = await raw_token(sf, waiting_run)
    cases = (
        [("t", "bad"), ("t", raw)],
        [("t", raw), ("t", "bad")],
        [("t", raw), ("t", raw)],
    )
    for params in cases:
        response = await client.get(APPROVE, headers=APPROVER | INERTIA, params=params)
        assert response.status_code == 200
        assert response.json()["props"]["valid"] is False


async def test_expiry_aligns_across_token_step_and_approve_page(sf, clock):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> dict:
        await run.sleep("nap", timedelta(hours=1))
        await run.token("gate", ttl=timedelta(days=3), role="admin")
        decision = await run.wait_for("gate", model=Decision, timeout=timedelta(days=3))
        return {"approved": decision.approved}

    define("t.aligned", flow)
    started = await start(sf, "t.aligned", claims=["gate"])
    await advance_run(sf, started.run_id)
    clock.advance(hours=2)
    await advance_run(sf, started.run_id)

    token_step = next(s for s in await steps(sf, started.run_id) if s.name == "token:gate")
    props = await _props(sf, started.tokens["gate"])
    assert props["valid"] is True and props["ready"] is True
    assert props["wait"]["expires_at"] == token_step.output["expires_at"]


async def test_shorter_wait_timeout_is_shown_as_page_expiry(sf, clock):
    clock.freeze()

    async def flow(run: Run, data: Empty) -> dict:
        await run.token("gate", ttl=timedelta(days=7), role="admin")
        decision = await run.wait_for("gate", model=Decision, timeout=timedelta(hours=2))
        return {"approved": decision.approved}

    define("t.shorter_wait", flow)
    started = await start(sf, "t.shorter_wait", claims=["gate"])
    await advance_run(sf, started.run_id)

    run = await load(sf, started.run_id)
    props = await _props(sf, started.tokens["gate"])
    assert props["valid"] is True and props["ready"] is True
    assert run.wake_at is not None
    assert props["wait"]["expires_at"] == run.wake_at.isoformat()
