"""Render the notification emails.

The text part is the caller's title, body and an absolute link; the HTML part
is the same content through :func:`html.escape`, so no caller ever reaches the
markup. The chrome (button, footer) is in the host's default locale, and the
footer links to the preferences page.
"""

from __future__ import annotations

import html
from collections.abc import Sequence
from typing import Any, Final

from simple_module_core.mailer.mail import MailMessage

from sm_notifications.core import constants
from sm_notifications.delivery.strings import catalogue_locale, text

__all__ = ["absolute", "render_digest", "render_one"]

_STYLE: Final = "font-family:sans-serif;color:#111;max-width:600px"
_FOOT: Final = "color:#666;font-size:12px"


def absolute(base_url: str, link: str) -> str:
    """``link`` (a path or an absolute URL already checked by ``notify()``) as an absolute URL;
    a path stays a path when the host has no public origin."""
    return f"{base_url.rstrip('/')}{link}" if link.startswith("/") else link


def _one_line(value: str) -> str:
    return " ".join(value.split())


def _paragraphs(value: str) -> str:
    return "<br>".join(html.escape(line) for line in value.splitlines())


def _link_html(url: str, label: str) -> str:
    return f'<a href="{html.escape(url, quote=True)}">{html.escape(label)}</a>'


def _footer(base_url: str, loc: str) -> tuple[str, str]:
    prefs = absolute(base_url, constants.PREFERENCES_URL)
    plain = f"--\n{text('footer', loc)}\n{text('manage', loc)}: {prefs}"
    rich = (
        f'<hr><p style="{_FOOT}">{html.escape(text("footer", loc))} '
        f"{_link_html(prefs, text('manage', loc))}</p>"
    )
    return plain, rich


def _page(loc: str, inner: str) -> str:
    return (
        f'<!DOCTYPE html><html lang="{html.escape(loc)}"><body style="{_STYLE}">'
        f"{inner}</body></html>"
    )


def _unsubscribe_headers(unsubscribe_url: str | None) -> dict[str, str]:
    """RFC 8058 one-click headers when ``unsubscribe_url`` is a wire-safe HTTPS URL."""
    if (
        not unsubscribe_url
        or not unsubscribe_url.startswith("https://")
        or len(unsubscribe_url) > constants.MAX_UNSUBSCRIBE_URL_LEN
        or not unsubscribe_url.isascii()
        or any(ord(c) <= 0x20 or ord(c) == 0x7F or c in "<>" for c in unsubscribe_url)
    ):
        return {}
    return {
        "List-Unsubscribe": f"<{unsubscribe_url}>",
        "List-Unsubscribe-Post": constants.UNSUBSCRIBE_HEADER_POST_VALUE,
    }


def _mail(
    to: str,
    subject: str,
    lines: list[str],
    parts: list[str],
    base_url: str,
    loc: str,
    *,
    unsubscribe_url: str | None = None,
) -> MailMessage:
    """The message: ``lines`` and ``parts`` (the text and HTML content), each with the footer."""
    plain_foot, rich_foot = _footer(base_url, loc)
    return MailMessage(
        to=to,
        subject=_one_line(subject),
        text="\n".join([*lines, "", plain_foot]) + "\n",
        html=_page(loc, "".join(parts) + rich_foot),
        headers=_unsubscribe_headers(unsubscribe_url),
    )


def render_one(
    notification: Any,
    base_url: str,
    locale: str,
    *,
    to: str,
    unsubscribe_url: str | None = None,
) -> MailMessage:
    """One notification as one email to ``to``."""
    loc = catalogue_locale(locale)
    title, body, link = notification.title, notification.body, notification.link
    url = absolute(base_url, link) if link else None
    lines, parts = [title], [f'<h1 style="font-size:18px">{html.escape(title)}</h1>']
    if body:
        lines += ["", body]
        parts.append(f"<p>{_paragraphs(body)}</p>")
    if url:
        lines += ["", f"{text('open', loc)}: {url}"]
        parts.append(f"<p>{_link_html(url, text('open', loc))}</p>")
    return _mail(to, title, lines, parts, base_url, loc, unsubscribe_url=unsubscribe_url)


def render_digest(
    items: Sequence[Any],
    base_url: str,
    locale: str,
    *,
    to: str,
    more: int = 0,
    unsubscribe_url: str | None = None,
) -> MailMessage:
    """Several notifications as one email; ``more`` counts the ones left out."""
    loc = catalogue_locale(locale)
    count = len(items) + more
    lines, parts = (
        [text("digest_intro", loc), ""],
        [f"<p>{html.escape(text('digest_intro', loc))}</p><ul>"],
    )
    for item in items:
        url = absolute(base_url, item.link) if item.link else None
        lines.append(f"- {item.title}" + (f" ({url})" if url else ""))
        if item.body:
            lines.append(f"  {_one_line(item.body)}")
        label = _link_html(url, item.title) if url else html.escape(item.title)
        body = f"<br>{html.escape(_one_line(item.body))}" if item.body else ""
        parts.append(f"<li>{label}{body}</li>")
    parts.append("</ul>")
    if more:
        lines += ["", text("digest_more", loc, count=more)]
        parts.append(f"<p>{html.escape(text('digest_more', loc, count=more))}</p>")
    return _mail(
        to,
        text("digest_subject", loc, count=count),
        lines,
        parts,
        base_url,
        loc,
        unsubscribe_url=unsubscribe_url,
    )
