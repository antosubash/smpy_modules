"""Shared fixtures and DB helpers for newsletter notification tests."""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest
from simple_module_db import finalize_session
from sm_newsletter.core import _notification_runtime as notif_runtime
from sm_newsletter.core import constants
from sm_newsletter.core import worker as newsletter_worker
from sm_newsletter.core.notifications import configure_app
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.models import Campaign, CampaignRender
from sm_notifications.core import worker as notif_worker
from sm_notifications.models import Notification
from sqlalchemy import select
from sqlmodel import col

NOW = dt.datetime(2026, 6, 1, 12, 0, tzinfo=dt.UTC)


def make_principal(
    user_id: str,
    *,
    roles: tuple[str, ...] = ("editor",),
    permissions: frozenset[str] = frozenset({constants.PERM_VIEW}),
) -> Any:
    return SimpleNamespace(
        user_id=user_id,
        roles=roles,
        permissions=permissions,
        has=lambda perm: "*" in permissions or perm in permissions,
    )


@pytest.fixture
def wire_worker(db_state, monkeypatch, captured_tasks):
    """Wire worker session factories and default author access to the test DB."""
    configure_app(None)
    monkeypatch.setattr(notif_worker, "worker_session_factory", lambda: db_state.session_factory)
    monkeypatch.setattr(
        newsletter_worker, "worker_session_factory", lambda: db_state.session_factory
    )

    async def _allow_principal(_session: Any, user_id: str, _tenant_id: str) -> Any:
        return make_principal(user_id)

    async def _allow_list(*_args: Any, **_kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(notif_runtime, "principal_for", _allow_principal)
    monkeypatch.setattr(notif_runtime, "can_read_campaign_list", _allow_list)
    monkeypatch.setattr(notif_runtime, "_worker_db_default_locale", lambda: None)
    yield db_state.session_factory
    configure_app(None)


async def make_campaign(
    sf: Any,
    *,
    tenant_id: str = "default",
    name: str = "Spring Update",
    status: str = "sending",
    created_by: str | None = "author-1",
    recipient_count: int = 5,
    sent_count: int = 5,
    failed_count: int = 0,
    bounced_count: int = 0,
    scheduled_at: dt.datetime | None = None,
) -> int:
    with tenant_scope(tenant_id):
        async with sf() as session:
            campaign = Campaign(
                tenant_id=tenant_id,
                name=name,
                list_type_key="news",
                subject="Subject",
                status=status,
                created_by=created_by,
                recipient_count=recipient_count,
                sent_count=sent_count,
                failed_count=failed_count,
                bounced_count=bounced_count,
                scheduled_at=scheduled_at,
                created_at=NOW,
                updated_at=NOW,
            )
            session.add(campaign)
            await session.flush()
            cid = campaign.id
            assert cid is not None
            if status == "scheduled":
                session.add(
                    CampaignRender(
                        tenant_id=tenant_id,
                        campaign_id=cid,
                        subject="Subject",
                        preheader="",
                        html="<p>Hi</p>",
                        text="Hi",
                        content_base="https://example.org",
                        public_base="https://example.org",
                        sender="news@example.org",
                        locale="en",
                        rendered_at=NOW,
                    )
                )
            await finalize_session(session)
    return cid


async def notifications_for(sf: Any, tenant_id: str) -> list[Notification]:
    with tenant_scope(tenant_id):
        async with sf() as session:
            stmt = (
                select(Notification)
                .where(col(Notification.tenant_id) == tenant_id)
                .order_by(col(Notification.created_at), col(Notification.id))
            )
            return list((await session.execute(stmt)).scalars().all())
