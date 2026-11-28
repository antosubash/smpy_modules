"""Worker principals use fresh session grants instead of cached HTTP grant sources."""

from pathlib import Path

from sm_events.reminders.runtime import web_runtime

from tests.support.tokens import install_directory


async def test_session_grants_are_read_on_every_lookup(events_app):
    app, state = events_app
    install_directory(app)
    grants = {"events.view"}

    async def cached_http(request, user):
        raise AssertionError("a worker must use the session grant source")

    async def live_session(db, user):
        return grants if user.id == "a" else set()

    app.state.sm.permissions.add_grant_source(cached_http, session_source=live_session)
    async with state.session_factory() as db:
        runtime = web_runtime(app)
        first = await runtime.recipients(db, tenant_id="default", user_ids=["a"])
        assert first["a"].principal.has("events.view")
        grants.clear()
        second = await runtime.recipients(db, tenant_id="default", user_ids=["a"])
        assert not second["a"].principal.has("events.view")


def test_the_doc_states_the_fresh_session_lookup():
    doc = (Path(__file__).resolve().parents[2] / "docs" / "reminders.md").read_text()
    assert "read fresh through `principal_for`" in doc
    assert "without the request's" in doc
