"""The approval page: the link helper, the props builder and the routes."""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from simple_module_core.access.resources import ResourcePrincipal
from simple_module_core.runtime.datetimes import utcnow
from sm_workflows.contracts import approval_path
from sm_workflows.core import constants as c
from sm_workflows.core.status import RunStatus
from sm_workflows.core.tenancy import tenant_scope
from sm_workflows.engine import tokens
from sm_workflows.models import WorkflowRun, WorkflowToken
from sm_workflows.web.approve import approve_props
from sqlalchemy import update
from sqlmodel import col

from tests.engine.support import insert_run, load

INVALID_KEYS = {"valid"}


def _principal(
    user_id: str = "admin-1", *perms: str, roles: tuple[str, ...] = ("admin",)
) -> ResourcePrincipal:
    return ResourcePrincipal(
        user_id=user_id, permissions=frozenset(perms), roles=frozenset(roles), tenant_id="default"
    )


async def _raw(sf, run_id: str, name: str = "approve") -> str:
    async with sf() as db:
        row = await tokens.get_token(db, run_id, name)
    assert row is not None
    return tokens.mint(run_id, name, row.nonce)


async def _props(sf, raw: str | None, principal=None, tenant: str = "default") -> dict:
    async with sf() as db:
        return await approve_props(db, tenant, raw, principal or _principal())


def test_approval_path_round_trips_a_token():
    raw = "a+b/c=d-_"
    path = approval_path(raw)
    assert path.startswith(f"{c.APPROVE_VIEW_PATH}?{c.TOKEN_QUERY}=")
    assert parse_qs(urlparse(path).query)[c.TOKEN_QUERY] == [raw]
    assert "+" not in path.split("=", 1)[1]


async def test_props_are_valid_for_a_fresh_token(sf, waiting_run):
    raw = await _raw(sf, waiting_run)
    props = await _props(sf, raw, _principal("admin-1", c.PERM_VIEW))
    assert props["valid"] is True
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
    raw = await _raw(sf, waiting_run)
    assert await _props(sf, raw, _principal("u", roles=("editor",))) == {"valid": False}
    mine = await _raw(sf, waiting_run, "mine")
    assert await _props(sf, mine, _principal("someone")) == {"valid": False}
    assert (await _props(sf, mine, _principal("u-1", roles=())))["valid"] is True


async def test_expired_and_consumed_tokens_are_invalid(sf, waiting_run):
    raw = await _raw(sf, waiting_run)
    async with sf() as db:
        await db.execute(
            update(WorkflowToken)
            .where(col(WorkflowToken.run_id) == waiting_run, col(WorkflowToken.name) == "approve")
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        await db.commit()
    assert await _props(sf, raw) == {"valid": False}

    consumed = await _raw(sf, waiting_run, "mine")
    async with sf() as db:
        await db.execute(
            update(WorkflowToken)
            .where(col(WorkflowToken.run_id) == waiting_run, col(WorkflowToken.name) == "mine")
            .values(consumed_at=utcnow())
        )
        await db.commit()
    assert await _props(sf, consumed, _principal("u-1")) == {"valid": False}


async def test_cancelled_run_is_invalid(sf, waiting_run):
    raw = await _raw(sf, waiting_run)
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
