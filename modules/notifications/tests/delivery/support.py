"""Shared builders for the delivery tests."""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime, timedelta
from typing import Any

from simple_module_db import all_tenants
from sm_notifications.core.settings import NotificationsSettings
from sm_notifications.core.tenancy import all_tenants as tagged
from sm_notifications.core.tenancy import tenant_scope
from sm_notifications.delivery.runtime import Lookup
from sm_notifications.models import Delivery, Notification
from sqlalchemy import select

BASE = "https://app.example.org"


class Boom:
    """A sender whose every send fails, quoting an address; ``calls`` counts the tries."""

    delivers_email = True

    def __init__(self) -> None:
        self.calls = 0

    async def send(self, message: Any) -> None:
        self.calls += 1
        raise ConnectionError("smtp said no to u@example.com")


class FakeRuntime:
    """A runtime whose directory is a dict: ``user -> address``, plus fixed skip codes."""

    def __init__(
        self,
        emails: dict[str, str],
        skipped: dict[str, str] | None = None,
        locale: str = "en",
        *,
        public_base_url: str = BASE,
        signing_secret: str = "test-notifications-secret",
    ) -> None:
        self.emails = emails
        self.skipped = skipped or {}
        self.public_base_url = public_base_url
        self.locale = locale
        self.signing_secret = signing_secret
        self.settings = NotificationsSettings()
        self.asked: list[tuple[str, set[str]]] = []

    async def lookup(self, db: Any, *, tenant_id: str, user_ids: Collection[str]) -> Lookup:
        self.asked.append((tenant_id, set(user_ids)))
        emails = {u: self.emails[u] for u in user_ids if u in self.emails}
        skipped = {u: self.skipped[u] for u in user_ids if u in self.skipped}
        return Lookup(emails=emails, skipped=skipped)


async def add_pending(
    db: Any,
    user: str,
    *,
    title: str = "Hello",
    body: str | None = "Body",
    link: str | None = "/x",
    channel: str = "email",
    status: str = "pending",
    at: datetime | None = None,
    sent_at: datetime | None = None,
    attempts: int = 0,
) -> Delivery:
    note = Notification(user_id=user, kind="demo.k", title=title, body=body, link=link)
    db.add(note)
    await db.flush()
    row = Delivery(
        notification_id=note.id,
        user_id=user,
        channel=channel,
        status=status,
        attempts=attempts,
        sent_at=sent_at,
    )
    if at is not None:
        row.next_attempt_at = at
    db.add(row)
    await db.flush()
    return row


async def seed_due(sf: Any, tenant: str, user: str, now: datetime) -> None:
    """Insert one due pending delivery row in ``tenant``."""
    with tenant_scope(tenant):
        async with sf() as db:
            await add_pending(db, user, at=now - timedelta(seconds=1))
            await db.commit()


async def delivery_statuses(sf: Any) -> dict[tuple[str, str], tuple[str, int]]:
    """Snapshot ``(tenant_id, user_id) -> (status, attempts)`` across all tenants."""
    with all_tenants():
        async with sf() as db:
            rows = (await db.execute(tagged(select(Delivery)))).scalars().all()
            return {(r.tenant_id, r.user_id): (r.status, r.attempts) for r in rows}
