"""Send a campaign to up to five addresses, as the subscriber would see it.

Before the lock: the campaign lookup (ruling C4), the cancelled check, the
sender configuration, the header inputs and the render, so a 404, 409 or 422
never waits behind the dispatcher. Inside the install-wide dispatch lock
(:mod:`sm_newsletter.sending.lock`, amendment 1): the exact header values
being sent are re-checked (amendment 5), the budget admits all the recipients
or none (ruling C2: a refusal is 429 with nothing sent and no ledger row), the
transport session opens (a relay that cannot be reached is 502, before any
row), and then per recipient the lock is renewed and one ledger row is
committed ``pending`` before its SMTP call and closed with the result after it.

The message is the campaign's own, with ``[TEST] `` before the subject, no
recipient name and the test unsubscribe link (R1), whose token the unsubscribe
page treats as forged.

**Who it may go to (#348).** The caller passes ``allowed``, the recipients
:func:`~sm_newsletter.campaigns.test_recipients.allowed_recipients` vouched for;
any other answers ``recipient_not_allowed``. Of the allowed, an address with a
``complaint`` or ``unsubscribed`` suppression in the tenant (any list: they are
tenant-wide, matched by the suppression table's address hash) answers
``suppressed``, saying nothing of which of the two it is (both sides hash the canonical form,
``normalise_email``, so a spelling variant matches). ``submitted`` adds the
raw forms each recipient was typed in, so a row a pre-#348 build wrote under
the legacy key of such a spelling is found too (``lookup_hashes``). Both are
decided before the lock, write no ledger row and use no budget; admission is
all-or-nothing over what is actually sent, and when nothing is left the lock
is not taken at all.

A result carries the outcome and a stable ``code`` only (``smtp_<reply>``,
``dispatch_busy``); the relay's reply text stays in the ledger row and the
server log.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from email.utils import formataddr
from typing import Any

from simple_module_db import finalize_session
from sqlalchemy.ext.asyncio import AsyncSession

from sm_newsletter.campaigns.access import Roles, require_campaign
from sm_newsletter.campaigns.checks import (
    check_campaign_headers,
    check_headers,
    check_keila_sender,
    check_sender,
)
from sm_newsletter.campaigns.keila_audience import resolve_keila_for_send
from sm_newsletter.content.blocks import parse_body
from sm_newsletter.content.context import render_context, test_unsubscribe_url
from sm_newsletter.content.render import WARN_RELATIVE, RenderInput, personalise, render
from sm_newsletter.core import constants
from sm_newsletter.core.clock import utcnow
from sm_newsletter.core.errors import (
    CampaignCancelled,
    DispatchBusy,
    InvalidCampaign,
    PublicBaseUrlRequired,
)
from sm_newsletter.core.headers import check_header_text
from sm_newsletter.core.settings import NewsletterSettings
from sm_newsletter.core.suppression.hashing import normalise_email
from sm_newsletter.core.suppression.store import suppressed
from sm_newsletter.models import Campaign
from sm_newsletter.sending import ledger
from sm_newsletter.sending.budget import admit
from sm_newsletter.sending.lock import dispatch_lock
from sm_newsletter.sending.transport import OutgoingMessage, transport_for, unsubscribe_headers
from sm_newsletter.sending.transport.keila import KeilaTransport

__test__ = False  # a module named test_*, not a pytest test module

__all__ = [
    "MAX_TEST_RECIPIENTS",
    "NOT_ALLOWED",
    "SUPPRESSED",
    "TEST_SUBJECT_PREFIX",
    "TestSendResult",
    "send_test",
]

logger = logging.getLogger(__name__)

MAX_TEST_RECIPIENTS = 5
TEST_SUBJECT_PREFIX = "[TEST] "
KIND = "test"
HOLDER = "test-send"
NOT_ALLOWED = "recipient_not_allowed"
SUPPRESSED = "suppressed"
# A test is refused for an address that asked not to be mailed; a bounce is not
# a refusal (the relay will say so again).
REFUSING_REASONS = (constants.REASON_COMPLAINT, constants.REASON_UNSUBSCRIBED)


@dataclass(frozen=True)
class TestSendResult:
    recipient: str
    outcome: str
    code: str | None = None
    """``smtp_<reply>`` for a relay answer, ``dispatch_busy``, or ``None``."""


def _smtp_code(code: int | None) -> str | None:
    return None if code is None else f"smtp_{code}"


async def send_test(
    app: Any,
    session: AsyncSession,
    *,
    tenant_id: str,
    campaign_id: int,
    recipients: list[str],
    allowed: Collection[str],
    roles: Roles,
    now: datetime | None = None,
    submitted: Mapping[str, Sequence[str]] | None = None,
) -> list[TestSendResult]:
    """Send campaign ``campaign_id`` to ``recipients`` (already normalised, 1 to 5),
    each of them only if it is in ``allowed`` and not suppressed.

    ``now`` pins the clock (tests): admission and every row use it. Without it
    each row is stamped when its SMTP call starts. If the SQLite lock's lease
    is lost mid-send (:meth:`HeldLock.renew`), the remaining recipients are
    not sent and answer ``failed`` / ``dispatch_busy`` with no ledger row.
    """
    if not 1 <= len(recipients) <= MAX_TEST_RECIPIENTS:
        raise InvalidCampaign("recipients: invalid length")
    settings: NewsletterSettings = getattr(app.state, constants.PACKAGE).settings
    factory = app.state.sm.db.session_factory
    # Outside the lock: a 404, 409 or 422 never waits behind the dispatcher.
    campaign = await require_campaign(
        session, tenant_id=tenant_id, campaign_id=campaign_id, roles=roles
    )
    if campaign.status == "cancelled":
        raise CampaignCancelled()
    if campaign.list_type_key == constants.KEILA_LIST_KEY:
        keila_cfg = await resolve_keila_for_send(
            session, tenant_id=tenant_id, default_base_url=settings.keila_default_base_url
        )
        check_keila_sender(settings, keila_cfg)
        transport: Any = KeilaTransport.from_config(keila_cfg)
    else:
        check_sender(settings)
        transport = transport_for(settings)
    check_campaign_headers(campaign)
    message = await _message(app, tenant_id, campaign, settings)
    refused = await _refusals(session, tenant_id, recipients, allowed, submitted or {})
    to_send = [r for r in recipients if r not in refused]
    await finalize_session(session)  # no read transaction held while waiting
    sent = await _deliver(
        session, factory, settings, message, transport, campaign_id, tenant_id, to_send, now
    )
    return [refused.get(r) or sent[r] for r in recipients]


async def _refusals(
    session: AsyncSession,
    tenant_id: str,
    recipients: list[str],
    allowed: Collection[str],
    submitted: Mapping[str, Sequence[str]],
) -> dict[str, TestSendResult]:
    """The recipients that are not sent, each with its result."""
    out = {r: TestSendResult(r, NOT_ALLOWED) for r in recipients if r not in allowed}
    vouched = [r for r in recipients if r not in out]
    if vouched:
        # Every spelling a row may be keyed by; all of them fold to normalise_email(r).
        emails = sorted({e for r in vouched for e in (r, *submitted.get(r, ()))})
        blocked = await suppressed(
            session, tenant_id=tenant_id, emails=emails, reasons=REFUSING_REASONS
        )
        out.update(
            {r: TestSendResult(r, SUPPRESSED) for r in vouched if normalise_email(r) in blocked}
        )
    return out


async def _deliver(
    session: AsyncSession,
    factory: Any,
    settings: NewsletterSettings,
    message: OutgoingMessage,
    transport: Any,
    campaign_id: int,
    tenant_id: str,
    recipients: list[str],
    now: datetime | None,
) -> dict[str, TestSendResult]:
    """Send to ``recipients`` under the dispatch lock; nothing to send takes no lock."""
    results: dict[str, TestSendResult] = {}
    if not recipients:
        return results
    async with dispatch_lock(factory, holder=HOLDER) as lock:
        # amendment 5: the exact values sent, before admission
        check_headers(message, ("sender", "subject", "reply_to"))
        await admit(factory, settings, n=len(recipients), now=now or utcnow())
        async with transport.session() as smtp:
            headers = dict(message.headers) if transport.supports_list_unsubscribe else {}
            for recipient in recipients:
                try:
                    await lock.renew()
                except DispatchBusy:
                    results[recipient] = TestSendResult(recipient, "failed", DispatchBusy.code)
                    continue
                attempt = await ledger.open_attempt(
                    session,
                    tenant_id=tenant_id,
                    campaign_id=campaign_id,
                    send_id=None,
                    kind=KIND,
                    recipient=recipient,
                    now=now or utcnow(),
                )
                await finalize_session(session)
                result = await smtp.send(replace(message, to=recipient, headers=headers))
                await ledger.close_attempt(session, attempt, result)
                await finalize_session(session)
                if result.outcome != "accepted":  # the reply text stays server-side
                    logger.info(
                        "newsletter.test_send.not_accepted",
                        extra={
                            "campaign_id": campaign_id,
                            "attempt_id": attempt.id,
                            "outcome": result.outcome,
                            "smtp_code": result.code,
                            "detail": result.detail,
                        },
                    )
                results[recipient] = TestSendResult(
                    recipient, result.outcome, _smtp_code(result.code)
                )
    return results


async def _message(
    app: Any, tenant_id: str, campaign: Campaign, settings: NewsletterSettings
) -> OutgoingMessage:
    """The campaign's test message, addressed to nobody yet."""
    ctx = await render_context(app, tenant_id=tenant_id)
    blocks = parse_body(campaign.body)
    template = render(RenderInput(campaign.subject, campaign.preheader, blocks), ctx)
    if WARN_RELATIVE in template.warnings:
        raise PublicBaseUrlRequired()
    unsubscribe = test_unsubscribe_url(ctx.public_base)
    email = personalise(template, first_name=None, unsubscribe_url=unsubscribe)
    name = campaign.from_name or settings.from_name
    return OutgoingMessage(
        ref=f"test campaign={campaign.id}",
        sender=formataddr((name, settings.from_address.strip())),
        to="",
        subject=check_header_text(TEST_SUBJECT_PREFIX + email.subject, field="subject"),
        html=email.html,
        text=email.text,
        reply_to=campaign.reply_to or settings.reply_to or None,
        headers=unsubscribe_headers(unsubscribe),
    )
