"""An uploaded import belongs to a real, active account with the captured rights."""

import pytest

from tests.support.tokens import install_directory


@pytest.fixture
def events_app(events_app):
    app, _ = events_app
    install_directory(app)
    app.state.sm.permissions.map_role("manager", ["events.view", "events.manage", "events.publish"])
    return events_app
