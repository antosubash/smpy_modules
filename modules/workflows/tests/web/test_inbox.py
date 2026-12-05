"""The approvals inbox: the props builder, the routes and the resume endpoint."""

from __future__ import annotations

from datetime import timedelta

import pytest
from simple_module_core.access.resources import ResourcePrincipal
from simple_module_core.runtime.datetimes import utcnow
from sm_workflows.core import constants as c
from sm_workflows.core.status import RunStatus, StepKind
from sm_workflows.core.tenancy import tenant_scope
from sm_workflows.engine import AdvanceOutcome, advance_run, tokens
from sm_workflows.engine.waits import token_step_name
from sm_workflows.models import WorkflowRun, WorkflowStep, WorkflowToken
from sm_workflows.web.inbox import inbox_props
from sqlalchemy import update
from sqlmodel import col

from tests.engine.support import insert_run, load
from tests.web.support import INERTIA, as_user


def _principal(
    user_id: str = "someone", *perms: str, roles: tuple[str, ...] = ()
) -> ResourcePrincipal:
    return ResourcePrincipal(
        user_id=user_id, permissions=frozenset(perms), roles=frozenset(roles), tenant_id="default"
    )


async def _props(sf, principal, page: int = 1, tenant: str = "default") -> dict:
    async with sf() as db:
        return await inbox_props(db, tenant, principal, page)


async def _add(sf, run_id: str, name: str, **fields) -> str:
    async with sf() as db:
        raw = await tokens.create_token(
            db, run_id, name, expires_at=utcnow() + timedelta(hours=1), **fields
        )
        await db.commit()
    return raw


async def _reach(sf, run_id: str, name: str) -> None:
    """Record that the run's ``run.token(name)`` ran (an unbound claim it has reached)."""
    async with sf() as db:
        db.add(
            WorkflowStep(
                run_id=run_id,
                seq=900,
                name=token_step_name(name),
                kind=StepKind.TOKEN.value,
                started_at=utcnow(),
            )
        )
        await db.commit()


def _names(props: dict) -> list[str]:
    return [i["wait"] for i in props["items"]]


async def test_role_user_and_unbound_bindings(sf, waiting_run):
    await _add(sf, waiting_run, "open")
    admin = await _props(sf, _principal("a", roles=("admin",)))
    assert _names(admin) == ["approve"]
    assert admin["total"] == 1
    item = admin["items"][0]
    assert item["run_id"] == waiting_run
    assert (item["workflow"], item["version"]) == ("t.approval", 1)
    assert item["binding"] == {"user": False, "role": "admin"}
    assert item["expires_at"] is not None
    assert admin["can"] == {"view": False}

    mine = await _props(sf, _principal("u-1", c.PERM_VIEW))
    assert _names(mine) == ["mine"]
    assert mine["items"][0]["binding"] == {"user": True, "role": None}
    assert mine["can"] == {"view": True}

    assert (await _props(sf, _principal("nobody")))["items"] == []
    resumer = _principal("r", c.PERM_RESUME)
    # An unbound claim the run has not reached yet is not answerable.
    assert (await _props(sf, resumer))["items"] == []
    await _reach(sf, waiting_run, "open")
    assert _names(await _props(sf, resumer)) == ["open"]


async def test_user_and_role_binding_needs_both(sf, waiting_run):
    await _add(sf, waiting_run, "both", user_id="u-9", role="admin")
    assert "both" not in _names(await _props(sf, _principal("u-9", roles=("editor",))))
    assert "both" not in _names(await _props(sf, _principal("x", roles=("admin",))))
    assert "both" in _names(await _props(sf, _principal("u-9", roles=("admin",))))


async def test_expired_consumed_and_cancelled_are_excluded(sf, waiting_run):
    principal = _principal("u-1", roles=("admin",))
    assert sorted(_names(await _props(sf, principal))) == ["approve", "mine"]
    async with sf() as db:
        await db.execute(
            update(WorkflowToken)
            .where(col(WorkflowToken.run_id) == waiting_run, col(WorkflowToken.name) == "approve")
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        await db.execute(
            update(WorkflowToken)
            .where(col(WorkflowToken.run_id) == waiting_run, col(WorkflowToken.name) == "mine")
            .values(consumed_at=utcnow())
        )
        await db.commit()
    assert (await _props(sf, principal))["items"] == []

    other = await insert_run(sf, "t.other", status=RunStatus.WAITING)
    await _add(sf, other, "approve", role="admin")
    assert _names(await _props(sf, principal)) == ["approve"]
    async with sf() as db:
        await db.execute(
            update(WorkflowRun)
            .where(col(WorkflowRun.id) == other)
            .values(status=RunStatus.CANCELLED)
        )
        await db.commit()
    assert (await _props(sf, principal))["items"] == []


@pytest.mark.unbound_tenant
async def test_other_tenants_are_excluded(sf):
    principal = _principal("a", roles=("admin",))
    with tenant_scope("other"):
        run_id = await insert_run(sf, "t.other", status=RunStatus.WAITING)
        await _add(sf, run_id, "approve", role="admin")
        assert len((await _props(sf, principal, tenant="other"))["items"]) == 1
    with tenant_scope("default"):
        assert (await _props(sf, principal))["items"] == []


async def test_pagination_at_25_and_26(sf):
    principal = _principal("a", roles=("admin",))
    for n in range(26):
        run_id = await insert_run(sf, "t.many", status=RunStatus.WAITING)
        await _add(sf, run_id, f"w{n}", role="admin")
        if n == 24:
            full = await _props(sf, principal)
            assert (len(full["items"]), full["pages"], full["total"]) == (25, 1, 25)
    first = await _props(sf, principal)
    assert (len(first["items"]), first["pages"], first["total"]) == (25, 2, 26)
    assert first["items"][0]["wait"] == "w25"
    second = await _props(sf, principal, page=2)
    assert (len(second["items"]), second["page"]) == (1, 2)
    assert (await _props(sf, principal, page=99))["page"] == 2


INBOX = c.INBOX_VIEW_PATH
API = c.ROUTE_PREFIX_API + "/inbox/{run}/{name}/resume"
# Signed in with neither workflows.view nor workflows.resume, but the bound role.
APPROVER = as_user("approver-1", roles=("admin",))


def _url(run_id: str, name: str) -> str:
    return API.format(run=run_id, name=name)


async def test_signed_out_is_401(client, waiting_run, sf):
    assert (await client.get(INBOX, headers=INERTIA)).status_code == 401
    body = {"approved": True}
    assert (await client.post(_url(waiting_run, "approve"), json=body)).status_code == 401
    assert (await load(sf, waiting_run)).status == RunStatus.WAITING


async def test_approver_without_view_or_resume_answers_a_role_bound_wait(client, waiting_run, sf):
    page = await client.get(INBOX, headers=APPROVER | INERTIA)
    assert page.status_code == 200, page.text
    body = page.json()
    assert body["component"] == c.PAGE_INBOX
    assert [i["wait"] for i in body["props"]["items"]] == ["approve"]
    assert body["props"]["can"] == {"view": False}

    answer = {"approved": True, "note": "ok"}
    posted = await client.post(_url(waiting_run, "approve"), headers=APPROVER, json=answer)
    assert posted.json() == {"result": "delivered"}
    again = await client.post(_url(waiting_run, "approve"), headers=APPROVER, json=answer)
    assert again.json() == {"result": "not_found"}
    assert await advance_run(sf, waiting_run) is AdvanceOutcome.COMPLETED
    assert (await load(sf, waiting_run)).output == {"approved": True, "note": "ok"}


async def test_unbound_wait_needs_resume(client, waiting_run, sf):
    await _add(sf, waiting_run, "open")
    answer = {"approved": True}
    no_resume = as_user("u-2", c.PERM_VIEW, roles=("admin",))
    page = await client.get(INBOX, headers=no_resume | INERTIA)
    assert [i["wait"] for i in page.json()["props"]["items"]] == ["approve"]
    denied = await client.post(_url(waiting_run, "open"), headers=no_resume, json=answer)
    assert denied.json() == {"result": "not_found"}
    resumer = as_user("u-3", c.PERM_RESUME)
    early = await client.post(_url(waiting_run, "open"), headers=resumer, json=answer)
    assert early.json() == {"result": "not_found"}  # not reached yet: nothing spent
    await _reach(sf, waiting_run, "open")
    page = await client.get(INBOX, headers=resumer | INERTIA)
    assert [i["wait"] for i in page.json()["props"]["items"]] == ["open"]
    allowed = await client.post(_url(waiting_run, "open"), headers=resumer, json=answer)
    assert allowed.json() == {"result": "delivered"}


async def test_wrong_actor_and_bad_input(client, waiting_run, sf):
    editor = as_user("e-1", c.PERM_VIEW, c.PERM_RESUME, roles=("editor",))
    refused = await client.post(
        _url(waiting_run, "approve"), headers=editor, json={"approved": True}
    )
    assert refused.json() == {"result": "not_found"}
    missing = await client.post(_url("nope", "approve"), headers=APPROVER, json={"approved": True})
    assert missing.json() == {"result": "not_found"}
    for body in ({"approved": "yes"}, {"approved": True, "note": "x" * (c.MAX_NOTE_LEN + 1)}):
        resp = await client.post(_url(waiting_run, "approve"), headers=APPROVER, json=body)
        assert resp.status_code == 422
    assert (await load(sf, waiting_run)).status == RunStatus.WAITING


async def test_menu_item_needs_no_permission():
    from simple_module_core.web.menu import MenuRegistry
    from sm_workflows.module import WorkflowsModule

    registry = MenuRegistry()
    WorkflowsModule().register_menu_items(registry)
    items = {i.label_key: i for i in registry.all_items}
    inbox = items[c.MENU_INBOX_LABEL_KEY]
    assert not inbox.permissions
    assert inbox.url == c.INBOX_VIEW_PATH
    workflows = items[c.MENU_LABEL_KEY]
    assert (inbox.group, inbox.order) == (workflows.group, workflows.order + 1)
    shown = registry.get_for_user(is_authenticated=True, roles=[], permissions=[])
    urls = [m["url"] for group in shown.values() for m in group]
    assert c.INBOX_VIEW_PATH in urls
    assert c.ADMIN_VIEW_URL not in urls
