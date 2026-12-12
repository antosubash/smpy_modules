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

from sm_newsletter.core import constants
from sm_newsletter.models import Campaign

__all__ = [
    "campaign_editor_link",
    "campaign_report_link",
    "notify_campaign_failed",
    "notify_campaign_finished",
    "notify_campaign_sent",
    "register_notification_kinds",
    "schedule_campaign_failed_notification",
]

logger = logging.getLogger(__name__)

_MAX_TITLE = 200
_MAX_BODY = 2000

_PAUSE_DESCRIPTIONS: dict[str, str] = {
    constants.PAUSE_SMTP_REJECTED: "Sending paused: the mail server rejected the messages.",
    constants.PAUSE_SMTP_AUTH: "Sending paused: the mail server refused the login.",
    constants.PAUSE_KEILA_AUTH: "Sending paused: Keila rejected the API key.",
    constants.PAUSE_KEILA_UNAVAILABLE: "Sending paused: Keila is not configured or unavailable.",
    constants.PAUSE_LIST_UNAVAILABLE: "Sending paused: the newsletter list is not available.",
    constants.PAUSE_HTTPS_REQUIRED: (
        "Sending paused: real mail requires https, but this campaign was rendered with an http"
        " address."
    ),
    constants.PAUSE_AUDIENCE_UNAVAILABLE: "Sending paused: the audience is no longer available.",
}


def campaign_editor_link(campaign_id: int) -> str:
    """Relative admin link to a campaign's editor and sending panel."""
    return f"{constants.VIEW_PREFIX}/campaigns/{campaign_id}"


def campaign_report_link(campaign_id: int) -> str:
    """Relative admin link to a campaign's delivery report."""
    return f"{constants.VIEW_PREFIX}/campaigns/{campaign_id}/report"


def _clip(text: str, limit: int) -> str:
    cleaned = text.replace("\0", "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def register_notification_kinds() -> bool:
    """Register newsletter notification kinds when ``simple_module_notifications`` is installed."""
    try:
        from sm_notifications.contracts import NotificationKind, register_kind
    except ImportError:
        return False
    register_kind(
        NotificationKind(
            key=constants.NOTIFICATION_KIND_CAMPAIGN_SENT,
            label_key=constants.NOTIFICATION_LABEL_KEY_CAMPAIGN_SENT,
            label=constants.NOTIFICATION_LABEL_CAMPAIGN_SENT,
        )
    )
    register_kind(
        NotificationKind(
            key=constants.NOTIFICATION_KIND_CAMPAIGN_FAILED,
            label_key=constants.NOTIFICATION_LABEL_KEY_CAMPAIGN_FAILED,
            label=constants.NOTIFICATION_LABEL_CAMPAIGN_FAILED,
        )
    )
    return True


async def _send_in_worker(
    *,
    tenant_id: str,
    author_id: str | None,
    kind: str,
    title: str,
    body: str,
    link: str,
    dedupe_key: str,
) -> bool:
    recipient = author_id.strip() if author_id else ""
    if not recipient:
        return False
    try:
        from sm_notifications.contracts import notify_in_worker
    except ImportError:
        return False
    register_notification_kinds()
    try:
        created = await notify_in_worker(
            tenant_id=tenant_id,
            recipients=[recipient],
            kind=kind,
            title=_clip(title, _MAX_TITLE),
            body=_clip(body, _MAX_BODY),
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
) -> bool:
    """Notify a campaign's author that delivery finished."""
    clean_name = name.replace("\0", "").strip()
    title = f"Campaign sent: {clean_name}" if clean_name else "Campaign sent"
    if failed_count > 0:
        body = (
            f"Sent to {sent_count} of {recipient_count} recipients ({failed_count} failed)."
        )
    elif recipient_count == 1:
        body = f"Sent to {sent_count} of 1 recipient."
    else:
        body = f"Sent to {sent_count} of {recipient_count} recipients."
    return await _send_in_worker(
        tenant_id=tenant_id,
        author_id=author_id,
        kind=constants.NOTIFICATION_KIND_CAMPAIGN_SENT,
        title=title,
        body=body,
        link=campaign_report_link(campaign_id),
        dedupe_key=f"newsletter:campaign:{campaign_id}:sent",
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
) -> bool:
    """Notify a campaign's author that sending failed or paused due to an error."""
    clean_name = name.replace("\0", "").strip()
    title = f"Campaign failed: {clean_name}" if clean_name else "Campaign failed"
    if reason_code is not None:
        body = _PAUSE_DESCRIPTIONS.get(
            reason_code, "Sending paused due to a delivery error."
        )
    elif failed_count == 1:
        body = "Delivery failed for 1 recipient."
    elif failed_count > 1:
        body = f"Delivery failed for all {failed_count} recipients."
    else:
        body = "Campaign delivery failed."
    return await _send_in_worker(
        tenant_id=tenant_id,
        author_id=author_id,
        kind=constants.NOTIFICATION_KIND_CAMPAIGN_FAILED,
        title=title,
        body=body,
        link=campaign_editor_link(campaign_id),
        dedupe_key=f"newsletter:campaign:{campaign_id}:failed:{revision}",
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
) -> bool:
    """Notify the author once a campaign finishes: ``failed`` if all failed, else ``sent``."""
    if sent_count == 0 and failed_count > 0:
        return await notify_campaign_failed(
            tenant_id=tenant_id,
            campaign_id=campaign_id,
            name=name,
            author_id=author_id,
            revision=revision,
            failed_count=failed_count,
        )
    return await notify_campaign_sent(
        tenant_id=tenant_id,
        campaign_id=campaign_id,
        name=name,
        author_id=author_id,
        recipient_count=recipient_count,
        sent_count=sent_count,
        failed_count=failed_count,
    )


async def schedule_campaign_failed_notification(
    session: AsyncSession,
    *,
    tenant_id: str,
    campaign_id: int,
    reason_code: str,
) -> None:
    """Queue a post-commit failure notification for an automated campaign pause."""
    if reason_code == constants.PAUSE_MANUAL:
        return
    row = (
        await session.execute(
            select(
                col(Campaign.name),
                col(Campaign.created_by),
                col(Campaign.revision),
            ).where(
                col(Campaign.id) == campaign_id,
                col(Campaign.tenant_id) == tenant_id,
            )
        )
    ).first()
    if row is None:
        return
    name, created_by, revision = row
    if not (created_by and created_by.strip()):
        return
    async def _deliver() -> None:
        await notify_campaign_failed(
            tenant_id=tenant_id,
            campaign_id=campaign_id,
            name=str(name),
            author_id=created_by,
            revision=int(revision),
            reason_code=reason_code,
        )

    register_on_commit(session, _deliver)


# Register at import time (never in on_startup) so both web and worker processes
# know newsletter's notification kinds as soon as this module is imported.
register_notification_kinds()
