"""Combined host migration metadata keeps every expected Events and Newsletter table."""

from __future__ import annotations

import pytest
from simple_module_db import build_module_metadata

EVENTS_TABLES = {
    "events_calendar",
    "events_event",
    "events_event_text",
    "events_occurrence_override",
    "events_category",
    "events_revision",
    "events_redirect",
    "events_calendar_redirect",
    "events_feed_token",
    "events_import",
    "events_import_item",
    "events_follow",
    "events_reminder_sent",
    "events_registration_count",
    "events_registration_seat",
    "events_subscription",
    "events_fetch_target",
    "events_external_item",
}

NEWSLETTER_TABLES = {
    "newsletter_campaign",
    "newsletter_campaign_render",
    "newsletter_segment",
    "newsletter_send",
    "newsletter_send_attempt",
    "newsletter_link",
    "newsletter_click",
    "newsletter_suppression",
    "newsletter_suppression_lift",
    "newsletter_dispatch_lock",
    "newsletter_import",
    "newsletter_import_row",
    "newsletter_keila_config",
}


@pytest.fixture(scope="module")
def host_metadata_tables() -> set[str]:
    return set(build_module_metadata().tables)


@pytest.mark.parametrize(
    ("prefix", "expected"),
    [
        ("events_", EVENTS_TABLES),
        ("newsletter_", NEWSLETTER_TABLES),
    ],
)
def test_host_metadata_has_expected_module_tables(
    host_metadata_tables: set[str], prefix: str, expected: set[str]
) -> None:
    assert {table for table in host_metadata_tables if table.startswith(prefix)} == expected
