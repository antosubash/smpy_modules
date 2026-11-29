"""Email masking for the share picker when directory users have no email (0.0.51+)."""

from __future__ import annotations

from sm_images.web.services.masking import (
    mask_email,
    matches_query,
    safe_display_name,
    visible_email,
)


def test_email_less_user_helpers_do_not_crash():
    assert mask_email(None) == ""
    assert visible_email(None, "amy") == ""
    assert matches_query("Amy Tester", None, "amy") is True
    assert matches_query("Amy Tester", None, "zzz") is False
    assert matches_query("amy@example.org", None, "amy") is False
    assert safe_display_name("Amy Tester", None, "amy") == "Amy Tester"
    assert safe_display_name("amy@example.org", None, "amy") == "***"
