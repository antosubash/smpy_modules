"""The host's ``demo.approval`` workflow, on the real host: started from the
console's API, driven past its pause on the test clock, approved through the
console's resume endpoint, and completed with the four timeline rows the run
page shows.

The ``workflow_runner`` fixture (``sm_workflows.testing``) takes over dispatch,
so the advances the endpoints schedule run inline here instead of on Celery.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import httpx
import pytest
from simple_module_hosting.auth.csrf import CSRF_HEADER

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "host"))

import demo_workflows  # noqa: E402
from sm_workflows.contracts import get_definition  # noqa: E402
from sm_workflows.core import constants  # noqa: E402
from sm_workflows.core.status import RunStatus  # noqa: E402

ADMIN = ("admin@example.test", "Admin-pass-12345!")
API = "/api/workflows"
DEMO_STEPS = ["prepare", "pause", "token:approval", "notify", "approval"]


@pytest.fixture
def host(migrated_db, monkeypatch):
    monkeypatch.setenv("SM_DATABASE_URL", f"sqlite+aiosqlite:///{migrated_db}")
    monkeypatch.setenv("SM_USERS_BOOTSTRAP_EMAIL", ADMIN[0])
    monkeypatch.setenv("SM_USERS_BOOTSTRAP_PASSWORD", ADMIN[1])
    monkeypatch.setenv("SM_RATE_LIMIT_PUBLIC", "100000/minute")
    monkeypatch.delenv(demo_workflows.SLEEP_ENV, raising=False)
    if get_definition(constants.DEMO_WORKFLOW) is None:
        # Another suite's tests reset the registry; the import-time
        # registration has to run again.
        importlib.reload(demo_workflows)
    sys.modules.pop("main", None)
    try:
        yield importlib.import_module("main").app
    finally:
        sys.modules.pop("main", None)


async def _signed_in_token(app, http: httpx.AsyncClient) -> str:
    """Sign in as the bootstrap admin; the CSRF token the console is handed."""
    signed = await http.post(
        "/api/users/auth/login", data={"username": ADMIN[0], "password": ADMIN[1]}
    )
    assert signed.status_code in (200, 204), signed.text
    headers = {"X-Inertia": "true", "X-Inertia-Version": str(app.state.sm.inertia_config.version)}
    page = await http.get("/admin/workflows/", headers=headers)
    assert page.status_code == 200, page.text[:300]
    assert page.json()["props"]["can"]["startDemo"] is True
    return page.json()["props"]["csrfToken"]


def test_the_demo_is_the_definition_the_console_offers():
    assert demo_workflows.DEMO_WORKFLOW == constants.DEMO_WORKFLOW


@pytest.mark.parametrize(
    ("raw", "seconds"), [(None, 60), ("0", 0), ("5", 5), ("-1", 60), ("soon", 60)]
)
def test_sleep_seconds(monkeypatch, raw, seconds):
    if raw is None:
        monkeypatch.delenv(demo_workflows.SLEEP_ENV, raising=False)
    else:
        monkeypatch.setenv(demo_workflows.SLEEP_ENV, raw)
    assert demo_workflows.sleep_seconds() == seconds


async def test_demo_run_from_start_to_approval(host, clock, workflow_runner):
    clock.freeze()
    async with host.router.lifespan_context(host):
        runner = workflow_runner(host)
        transport = httpx.ASGITransport(app=host)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            csrf = {CSRF_HEADER: await _signed_in_token(host, http)}

            started = await http.post(f"{API}/demo/start", headers=csrf)
            assert started.status_code == 200, started.text
            run_id = started.json()["run_id"]
            approval_path = started.json()["approval_path"]
            assert approval_path.startswith(f"{constants.APPROVE_VIEW_PATH}?")

            assert await runner.run_until_idle(run_id) is RunStatus.SLEEPING
            assert await runner.advance(run_id, seconds=59) is RunStatus.SLEEPING
            assert await runner.advance(run_id, seconds=2) is RunStatus.WAITING

            # The link the start returned opens the approval page for the admin
            # (the early claim took the ``admin`` binding at the token step).
            inertia = {
                "X-Inertia": "true",
                "X-Inertia-Version": str(host.state.sm.inertia_config.version),
            }
            page = await http.get(approval_path, headers=inertia)
            assert page.status_code == 200, page.text[:300]
            assert page.json()["component"] == constants.PAGE_APPROVE
            assert page.json()["props"]["valid"] is True
            assert page.json()["props"]["wait"]["binding"]["role"] == "admin"

            # The ``notify`` step told the initiator, and the parked approval wait
            # notified the ``admin`` role holders with a link to My approvals.
            listed = await http.get("/api/notifications")
            assert listed.status_code == 200, listed.text
            items = listed.json()["items"]
            assert {(i["kind"], i["link"]) for i in items} == {
                (demo_workflows.NOTIFICATION_KIND, f"/admin/workflows/{run_id}"),
                (constants.NOTIF_KIND_APPROVAL_REQUESTED, constants.INBOX_VIEW_PATH),
            }

            resumed = await http.post(
                f"{API}/runs/{run_id}/waits/approval/resume",
                json={"approved": True, "note": "looks good"},
                headers=csrf,
            )
            assert resumed.status_code == 200, resumed.text
            assert resumed.json() == {"result": "delivered"}

        assert await runner.run_until_idle(run_id) is RunStatus.COMPLETED
        assert (await runner.get(run_id)).output == {"approved": True, "note": "looks good"}
        steps = await runner.steps(run_id)
        assert [s.name for s in steps] == DEMO_STEPS
        assert steps[0].output == {"prepared": True}


async def test_a_zero_pause_goes_straight_to_the_wait(host, clock, workflow_runner, monkeypatch):
    """What the e2e host runs with (``SM_WORKFLOWS_DEMO_SLEEP_SECONDS=0``)."""
    monkeypatch.setenv(demo_workflows.SLEEP_ENV, "0")
    clock.freeze()
    async with host.router.lifespan_context(host):
        runner = workflow_runner(host)
        run_id = await runner.start(constants.DEMO_WORKFLOW)
        assert await runner.run_until_idle(run_id) is RunStatus.WAITING
        names = [s.name for s in await runner.steps(run_id)]
        assert names == DEMO_STEPS
