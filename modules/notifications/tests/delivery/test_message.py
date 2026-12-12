from __future__ import annotations

from sm_notifications.delivery.message import render_digest, render_one
from sm_notifications.models import Notification

from tests.delivery.support import BASE


def _note(**kw):
    values = {"user_id": "u", "kind": "demo.k", "title": "Hello", "body": "Line", "link": "/x"}
    values.update(kw)
    return Notification(**values)


def test_text_part_has_title_body_and_absolute_link():
    msg = render_one(_note(), BASE, "en", to="u@example.com")
    assert msg.to == "u@example.com"
    assert msg.subject == "Hello"
    assert "Hello" in msg.text and "Line" in msg.text
    assert f"{BASE}/x" in msg.text


def test_html_escapes_caller_text():
    msg = render_one(
        _note(title="<script>alert(1)</script>", body="<b>x</b>"), BASE, "en", to="u@example.com"
    )
    assert msg.html is not None
    assert "<script>" not in msg.html and "&lt;script&gt;" in msg.html
    assert "<b>x</b>" not in msg.html


def test_footer_links_to_preferences():
    msg = render_one(_note(), BASE, "en", to="u@example.com")
    assert f"{BASE}/notifications/preferences" in msg.text
    assert f'href="{BASE}/notifications/preferences"' in (msg.html or "")


def test_subject_is_one_line():
    msg = render_one(_note(title="a\r\nBcc: x@evil"), BASE, "en", to="u@example.com")
    assert "\n" not in msg.subject and "\r" not in msg.subject


def test_absolute_link_kept_and_no_link():
    msg = render_one(_note(link=f"{BASE}/y"), BASE, "en", to="u@example.com")
    assert f"{BASE}/y" in msg.text
    bare = render_one(_note(link=None, body=None), BASE, "en", to="u@example.com")
    assert "Hello" in bare.text


def test_german_chrome():
    msg = render_one(_note(), BASE, "de", to="u@example.com")
    assert "Benachrichtigungseinstellungen" in msg.text


def test_digest_lists_items():
    items = [_note(title=f"T{i}", link=f"/n/{i}") for i in range(3)]
    msg = render_digest(items, BASE, "en", to="u@example.com")
    assert "3" in msg.subject
    for i in range(3):
        assert f"T{i}" in msg.text and f"{BASE}/n/{i}" in msg.text
    assert f"{BASE}/notifications/preferences" in msg.text
    assert msg.html is not None and "T2" in msg.html


def test_catalogue_locale_accepts_multiple_candidates_and_shipped_only():
    from sm_notifications.delivery.strings import catalogue_locale

    assert catalogue_locale(None, "fr-FR", "de-AT") == "de"
    assert catalogue_locale("../etc/passwd", "zz") == "en"


def test_list_unsubscribe_headers_only_for_safe_https_urls():
    url = f"{BASE}/notifications/unsubscribe/tok123"
    msg = render_one(_note(), BASE, "en", to="u@example.com", unsubscribe_url=url)
    assert msg.headers == {
        "List-Unsubscribe": f"<{url}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }

    digest_msg = render_digest([_note()], BASE, "en", to="u@example.com", unsubscribe_url=url)
    assert digest_msg.headers == msg.headers

    for bad_url in (
        "/notifications/unsubscribe/tok",
        "http://app.example.com/notifications/unsubscribe/tok",
        "https://app.example.com/notifications/unsubscribe/tok\r\nBcc: x@evil",
        "https://app.example.com/notifications/unsubscribe/tok>",
        f"https://app.example.com/notifications/unsubscribe/{'a' * 960}",
    ):
        assert (
            render_one(_note(), BASE, "en", to="u@example.com", unsubscribe_url=bad_url).headers
            == {}
        )

    none_msg = render_one(_note(), BASE, "en", to="u@example.com")
    assert none_msg.headers == {}
