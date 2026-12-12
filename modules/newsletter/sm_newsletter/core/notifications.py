"""Optional notifications integration for campaign delivery outcomes.

Registers ``newsletter.campaign_sent`` and ``newsletter.campaign_failed`` at
import time when ``simple_module_notifications`` is installed, and sends
best-effort author notifications from the dispatcher worker path after commit.
When notifications is absent, unmounted, or fails, campaign delivery continues
unaffected.
"""

from __future__ import annotations

import logging

from simple_module_db.engine.callbacks import register_on_commit
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_newsletter.core import _notification_format as fmt
from sm_newsletter.core import constants
from sm_newsletter.core._notification_runtime import (
    SessionFactory,
    author_can_view_campaign,
    check_author_access_in_worker,
    configure_app,
    notification_locale,
    notifications_available,
    register_notification_kinds,
)
from sm_newsletter.core.links import campaign_editor_link, campaign_report_link
from sm_newsletter.models import Campaign

__all__ = [
    "campaign_editor_link",
    "campaign_report_link",
    "configure_app",
    "notifications_available",
    "notify_campaign_failed",
    "notify_campaign_finished",
    "notify_campaign_sent",
    "register_notification_kinds",
    "schedule_campaign_failed_notification",
]

logger = logging.getLogger(__name__)


async def _send_in_worker(
    *,
    tenant_id: str,
    campaign_id: int,
    author_id: str | None,
    kind: str,
    title: str,
    body: str,
    link: str,
    dedupe_key: str,
    list_type_key: str | None = None,
    session_factory: SessionFactory | None = None,
    access_verified: bool = False,
) -> bool:
    recipient = author_id.strip() if author_id else ""
    if not recipient or not notifications_available():
        return False
    if not access_verified and not await check_author_access_in_worker(
        tenant_id=tenant_id,
        campaign_id=campaign_id,
        author_id=recipient,
        list_type_key=list_type_key,
        session_factory=session_factory,
    ):
        return False
    try:
        from sm_notifications.contracts import notify_in_worker
    except ImportError:
        return False
    try:
        created = await notify_in_worker(
            tenant_id=tenant_id,
            recipients=[recipient],
            kind=kind,
            title=title,
            body=fmt.clip(body, fmt.MAX_BODY),
            link=link,
            dedupe_key=dedupe_key,
        )
    except Exception as exc:
        logger.warning(
            "newsletter: could not deliver %s notification for tenant %s (%s)",
            kind,
            tenant_id,
            type(exc).__name__,
        )
        return False
    return bool(created)


async def notify_campaign_sent(
    *,
    tenant_id: str,
    campaign_id: int,
    name: str,
    author_id: str | None,
    recipient_count: int,
    sent_count: int,
    failed_count: int = 0,
    bounced_count: int = 0,
    list_type_key: str | None = None,
    session_factory: SessionFactory | None = None,
    locale: str | None = None,
) -> bool:
    """Notify a campaign's author that delivery finished."""
    lang = notification_locale(locale)
    return await _send_in_worker(
        tenant_id=tenant_id,
        campaign_id=campaign_id,
        author_id=author_id,
        kind=constants.NOTIFICATION_KIND_CAMPAIGN_SENT,
        title=fmt.build_title("sent_title", "campaign_sent", name, locale=lang),
        body=fmt.sent_body(
            recipient_count=recipient_count,
            sent_count=sent_count,
            unsuccessful_count=failed_count + bounced_count,
            locale=lang,
        ),
        link=campaign_report_link(campaign_id),
        dedupe_key=f"newsletter:campaign:{campaign_id}:sent",
        list_type_key=list_type_key,
        session_factory=session_factory,
    )


async def notify_campaign_failed(
    *,
    tenant_id: str,
    campaign_id: int,
    name: str,
    author_id: str | None,
    revision: int,
    reason_code: str | None = None,
    failed_count: int = 0,
    bounced_count: int = 0,
    list_type_key: str | None = None,
    session_factory: SessionFactory | None = None,
    locale: str | None = None,
    _access_verified: bool = False,
) -> bool:
    """Notify a campaign's author that sending failed or paused due to an error."""
    lang = notification_locale(locale)
    return await _send_in_worker(
        tenant_id=tenant_id,
        campaign_id=campaign_id,
        author_id=author_id,
        kind=constants.NOTIFICATION_KIND_CAMPAIGN_FAILED,
        title=fmt.build_title("failed_title", "campaign_failed", name, locale=lang),
        body=fmt.failed_body(
            reason_code=reason_code,
            unsuccessful_count=failed_count + bounced_count,
            locale=lang,
        ),
        link=campaign_editor_link(campaign_id),
        dedupe_key=f"newsletter:campaign:{campaign_id}:failed:{revision}",
        list_type_key=list_type_key,
        session_factory=session_factory,
        access_verified=_access_verified,
    )


async def notify_campaign_finished(
    *,
    tenant_id: str,
    campaign_id: int,
    name: str,
    author_id: str | None,
    revision: int,
    recipient_count: int,
    sent_count: int,
    failed_count: int,
    bounced_count: int = 0,
    list_type_key: str | None = None,
    session_factory: SessionFactory | None = None,
    locale: str | None = None,
) -> bool:
    """Notify the author on finish: ``failed`` if all failed/bounced, else ``sent``."""
    if sent_count == 0 and (failed_count + bounced_count) > 0:
        return await notify_campaign_failed(
            tenant_id=tenant_id,
            campaign_id=campaign_id,
            name=name,
            author_id=author_id,
            revision=revision,
            failed_count=failed_count,
            bounced_count=bounced_count,
            list_type_key=list_type_key,
            session_factory=session_factory,
            locale=locale,
        )
    return await notify_campaign_sent(
        tenant_id=tenant_id,
        campaign_id=campaign_id,
        name=name,
        author_id=author_id,
        recipient_count=recipient_count,
        sent_count=sent_count,
        failed_count=failed_count,
        bounced_count=bounced_count,
        list_type_key=list_type_key,
        session_factory=session_factory,
        locale=locale,
    )


async def schedule_campaign_failed_notification(
    session: AsyncSession,
    *,
    tenant_id: str,
    campaign_id: int,
    reason_code: str,
) -> None:
    """Queue a post-commit failure notification for an automated campaign pause."""
    if reason_code == constants.PAUSE_MANUAL or not notifications_available():
        return
    try:
        async with session.begin_nested():
            row = (
                await session.execute(
                    select(
                        col(Campaign.name),
                        col(Campaign.created_by),
                        col(Campaign.revision),
                        col(Campaign.list_type_key),
                    ).where(
                        col(Campaign.id) == campaign_id,
                        col(Campaign.tenant_id) == tenant_id,
                    )
                )
            ).first()
            if row is None:
                return
            name, created_by, revision, list_type_key = row
            recipient = created_by.strip() if created_by else ""
            if not recipient:
                return
            if not await author_can_view_campaign(
                session,
                tenant_id=tenant_id,
                campaign_id=campaign_id,
                author_id=recipient,
                list_type_key=str(list_type_key),
            ):
                return
    except Exception as exc:
        logger.warning(
            "newsletter.notifications: could not prepare pause notification for campaign %s (%s)",
            campaign_id,
            type(exc).__name__,
        )
        return

    async def _deliver() -> None:
        await notify_campaign_failed(
            tenant_id=tenant_id,
            campaign_id=campaign_id,
            name=str(name),
            author_id=recipient,
            revision=int(revision),
            reason_code=reason_code,
            list_type_key=str(list_type_key),
            _access_verified=True,
        )

    register_on_commit(session, _deliver)


# Register once at import time (never in on_startup) so both web and worker processes
# know newsletter's notification kinds as soon as this module is imported.
register_notification_kinds()
