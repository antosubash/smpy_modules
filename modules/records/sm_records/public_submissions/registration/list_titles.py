"""Current event titles for an organiser's list; the stored registration stays a snapshot."""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from sm_records.models import RecordType
from sm_records.public_submissions.registration import seats
from sm_records.web.schemas.schemas import RecordRead


async def refresh_titles(db: AsyncSession, rtype: RecordType, rows: list[RecordRead]) -> None:
    """Resolve the whole page in bounded contract batches, falling back to its stored titles."""
    if not rows or not seats.is_registration(rtype) or not seats.available():
        return
    by_locale: dict[str, list[RecordRead]] = {}
    for row in rows:
        by_locale.setdefault(row.data.get("sm_locale") or row.locale, []).append(row)
    for locale, local_rows in by_locale.items():
        refs: dict[str, tuple[uuid.UUID, str]] = {}
        for row in local_rows:
            try:
                refs[row.uuid] = (uuid.UUID(row.data["sm_event_id"]), row.data["sm_occurrence_key"])
            except (KeyError, ValueError, TypeError):
                continue
        unique = list(dict.fromkeys(refs.values()))
        facts = {}
        for start in range(0, len(unique), 200):
            facts.update(
                await seats.integration().summaries(
                    db,
                    tenant_id=rtype.tenant_id,
                    refs=unique[start : start + 200],
                    locale=locale,
                )
            )
        for row in local_rows:
            event = facts.get(refs.get(row.uuid))
            if event is not None:
                row.data = {**row.data, "sm_event_title": event.title}
