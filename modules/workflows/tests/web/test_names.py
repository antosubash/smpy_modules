"""Display names on the console pages, and the lenient ``?page=`` parameter."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from simple_module_core.access.user_directory import DirectoryUser, set_user_directory
from sm_workflows.core import constants as c
from sm_workflows.models import WorkflowRun
from sm_workflows.web.queries import page_number
from sqlalchemy import update
from sqlmodel import col

from tests.engine.support import Empty, define, insert_run
from tests.web.support import ADMIN, INERTIA, build_app, raw_token

RUNS = f"{c.ADMIN_VIEW_PREFIX}/"
INBOX = c.INBOX_VIEW_PATH
APPROVE = c.APPROVE_VIEW_PATH


class _Directory:
    def __init__(self, *users: DirectoryUser, fail: bool = False) -> None:
        self.users = {u.id: u for u in users}
        self.fail = fail
        self.calls: list[set[str]] = []

    async def get_many(self, db, ids, **_kw):
        self.calls.append(set(ids))
        if self.fail:
            raise RuntimeError("directory down u-secret")
        return {i: self.users[i] for i in ids if i in self.users}


@pytest_asyncio.fixture
async def named(db_state) -> AsyncIterator[tuple[AsyncClient, object]]:
    app = build_app(db_state)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http, app


async def _noop(run, data: Empty) -> None:
    return None


async def _get(http, url: str, **params) -> dict:
    response = await http.get(url, headers=ADMIN | INERTIA, params=params)
    assert response.status_code == 200, response.text
    return response.json()["props"]


async def _initiated(sf, run_id: str, user: str) -> None:
    async with sf() as db:
        await db.execute(
            update(WorkflowRun).where(col(WorkflowRun.id) == run_id).values(initiator_user_id=user)
        )
        await db.commit()


async def test_names_resolved_in_one_batch_with_id_fallback(named, sf):
    http, app = named
    define("t.a", _noop)
    directory = _Directory(DirectoryUser(id="u-1", email="a@x.org", full_name="Ada"))
    set_user_directory(app, directory)
    await insert_run(sf, "t.a", initiator_user_id="u-1")
    await insert_run(sf, "t.a", initiator_user_id="u-2")
    await insert_run(sf, "t.a")
    rows = {r["initiator_user_id"]: r for r in (await _get(http, RUNS))["runs"]}
    assert rows["u-1"]["initiator_name"] == "Ada"
    assert rows["u-2"]["initiator_name"] is None
    assert rows[None]["initiator_name"] is None
    assert directory.calls == [{"u-1", "u-2"}]


async def test_run_page_names_initiator_and_bound_user(named, sf, waiting_run):
    http, app = named
    set_user_directory(
        app,
        _Directory(
            DirectoryUser(id="u-1", email="a@x.org", full_name="Ada"),
            DirectoryUser(id="u-0", email="z@x.org"),
        ),
    )
    await _initiated(sf, waiting_run, "u-0")
    props = await _get(http, f"{RUNS}{waiting_run}")
    assert props["run"]["initiator_name"] == "z@x.org"
    waits = {w["name"]: w for w in props["waits"]}
    assert waits["mine"]["user_name"] == "Ada"
    assert waits["approve"]["user_name"] is None


async def test_inbox_and_approve_carry_the_initiator(named, sf, waiting_run):
    http, app = named
    set_user_directory(app, _Directory(DirectoryUser(id="u-0", email="z@x.org", full_name="Zed")))
    await _initiated(sf, waiting_run, "u-0")
    item = (await _get(http, INBOX))["items"][0]
    assert (item["initiator_user_id"], item["initiator_name"]) == ("u-0", "Zed")
    raw = await raw_token(sf, waiting_run)
    props = await _get(http, APPROVE, t=raw)
    assert props["run"]["initiator_name"] == "Zed"


async def test_a_failing_directory_leaves_names_none_and_pages_ok(named, sf, waiting_run, caplog):
    http, app = named
    set_user_directory(app, _Directory(fail=True))
    await _initiated(sf, waiting_run, "u-0")
    runs = await _get(http, RUNS)
    assert runs["runs"][0]["initiator_name"] is None
    assert (await _get(http, INBOX))["items"][0]["initiator_name"] is None
    props = await _get(http, f"{RUNS}{waiting_run}")
    assert props["run"]["initiator_name"] is None
    assert all(w["user_name"] is None for w in props["waits"])
    raw = await raw_token(sf, waiting_run)
    assert (await _get(http, APPROVE, t=raw))["run"]["initiator_name"] is None
    assert "RuntimeError" in caplog.text
    assert "u-secret" not in caplog.text


async def test_no_directory_gives_no_names(named, sf):
    http, _ = named
    define("t.a", _noop)
    await insert_run(sf, "t.a", initiator_user_id="u-1")
    assert (await _get(http, RUNS))["runs"][0]["initiator_name"] is None


@pytest.mark.parametrize("raw", ["0", "-1", "abc", "", "1.5"])
@pytest.mark.parametrize("url", [RUNS, INBOX])
async def test_lenient_page_is_page_one(named, sf, url, raw):
    http, _ = named
    props = await _get(http, url, page=raw)
    assert props["page"] == 1


async def test_page_beyond_the_last_is_clamped(named):
    http, _ = named
    assert (await _get(http, RUNS, page="99"))["page"] == 1
    assert (await _get(http, INBOX, page="99"))["page"] == 1


def test_page_number():
    assert [page_number(v) for v in (None, "", "0", "-3", "x", "2", "07")] == [1, 1, 1, 1, 1, 2, 7]


async def test_page_param_length_cap(named):
    http, _ = named
    assert (await _get(http, RUNS, page="1" * 12))["page"] == 1
    response = await http.get(RUNS, headers=ADMIN | INERTIA, params={"page": "1" * 13})
    assert response.status_code == 422
