from __future__ import annotations

from sm_notifications.delivery import digest
from sm_notifications.delivery.digest import run_digest

from tests.delivery.support import FakeRuntime
from tests.delivery.test_digest import AT_HOUR, _digest_rows, _last, _settings, _statuses


async def test_an_error_while_sending_gives_the_window_back(db, captured_mail, monkeypatch):
    """A crash after the claim committed must not cost the user the day's digest."""
    runtime = FakeRuntime({"u": "u@example.com", "v": "v@example.com"})
    await _settings(db, "u")
    await _settings(db, "v")
    await _digest_rows(db, "u", 2)
    await _digest_rows(db, "v", 1)
    await db.commit()
    real = digest._send_digest

    async def flaky(db_, sender, rt, user, address, last):
        if user == "u":
            raise RuntimeError("db exploded for u@example.com")
        return await real(db_, sender, rt, user, address, last)

    monkeypatch.setattr(digest, "_send_digest", flaky)
    assert await run_digest(runtime, db, AT_HOUR) == 1
    assert await _last(db, "u") is None
    assert await _statuses(db, "u") == [("digest", None, False)] * 2
    assert await _last(db, "v") is not None
