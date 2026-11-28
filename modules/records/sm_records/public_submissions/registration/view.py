"""``RegistrationView``: what one occurrence offers, and the form only while it is open (PR 9).

One uncached read, called by the (publicly cacheable) event page's panel. It answers **one 404** for
everything that is not a public, published event with this type as its registration form: an
unknown or non-registration type, a malformed or missing event or occurrence, a draft, a private
calendar, another tenant's event, an occurrence that does not exist. Nothing here says who is
registered, and the counts are the event's own (seats left only if it shows them).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from sm_records.core import locales
from sm_records.core.settings import RecordsSettings
from sm_records.core.tenancy import bound_tenant
from sm_records.models import RecordType
from sm_records.public_submissions.definition import registration_definition
from sm_records.public_submissions.registration import seats
from sm_records.public_submissions.registration.tokens import (
    canonical_reference,
    registration_locale,
)
from sm_records.public_submissions.tokens import host_secret
from sm_records.records.services.errors import NotFound
from sm_records.records.services.public import NOT_FOUND
from sm_records.records.services.types import get_type
from sm_records.web.schemas.public_submissions import KIND_REGISTRATION
from sm_records.web.schemas.public_submissions_api import (
    RegistrationAvailability,
    RegistrationEventInfo,
    RegistrationView,
)

__all__ = ["registration_view"]


async def _type(db: AsyncSession, type_key: str) -> RecordType:
    try:
        rtype = await get_type(db, type_key)
    except NotFound:
        raise NotFound(NOT_FOUND) from None
    if (rtype.public_submissions or {}).get("kind") != KIND_REGISTRATION or not seats.available():
        raise NotFound(NOT_FOUND)
    return rtype


def _iso(value: Any) -> str | None:
    return None if value is None else value.isoformat()


async def registration_view(
    app: Any,
    db: AsyncSession,
    type_key: str,
    calendar: str,
    event: str,
    occurrence: str,
    locale: str | None,
    settings: RecordsSettings,
) -> RegistrationView:
    rtype = await _type(db, type_key)
    lang = registration_locale(locale, locales.default(settings))
    try:
        canonical_reference(calendar, event, occurrence, lang)
    except ValueError:
        raise NotFound(NOT_FOUND) from None
    ref = await seats.integration().resolve_public(
        db,
        tenant_id=bound_tenant(),
        calendar_slug=calendar,
        event_slug=event,
        occurrence=occurrence,
        locale=lang,
    )
    if ref is None:
        raise NotFound(NOT_FOUND)
    event_id, key = ref
    found = await seats.integration().describe(
        db,
        tenant_id=bound_tenant(),
        event_id=event_id,
        occurrence_key=key,
        target=rtype.key,
        locale=lang,
    )
    if found.state == "unavailable" or found.event is None:
        raise NotFound(NOT_FOUND)
    state = found.state
    enabled = bool((rtype.public_submissions or {}).get("enabled"))
    if state == "open" and not enabled:
        state = "closed"  # switched off: it says so, it does not pretend to be absent
    form = None
    if state == "open":
        form = registration_definition(
            rtype,
            settings,
            secret=host_secret(app),
            tenant=bound_tenant(),
            locale=lang,
            calendar_slug=calendar,
            event_slug=event,
            occurrence=occurrence,
            event_id=event_id,
            occurrence_key=key,
        )
    double = bool((rtype.public_submissions or {}).get("double_opt_in", True))
    return RegistrationView(
        availability=RegistrationAvailability(
            state=state,  # type: ignore[arg-type]
            seats_left=found.seats_left if double else None,
            few_left=found.few_left and not double,
            opens_at=_iso(found.opens_at),
            closes_at=_iso(found.closes_at),
            opens_text=found.opens_text,
            closes_text=found.closes_text,
        ),
        event=RegistrationEventInfo(
            title=found.event.title,
            when_text=found.event.when_text,
            venue_name=found.event.venue_name,
            address=found.event.address,
        ),
        definition=form,
    )
