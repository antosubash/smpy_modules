"""Absolute URLs, cache policy and ETags for everything news serves publicly.

One copy, because the article viewer, the archive pages, the sitemap and the
feed all have to agree about what this site is called and how long its pages may
be held — and the first three used to agree only by having been written on the
same afternoon.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime
from typing import Any

from fastapi import Request, Response
from simple_module_core.settings.environments import NON_PROD_ENVIRONMENTS

from news.core import tenancy
from news.core.settings import NewsSettings, public_article_path

_log = logging.getLogger("simple_module.news")

#: What a rendered page varies on besides the URL: the representation, and the
#: viewer — the ``locale`` cookie or ``Accept-Language`` picks the chrome's
#: language, and the session decides who is signed in (#94).
PER_VIEWER_VARY = ("X-Inertia", "Cookie", "Accept-Language")
#: A signed-in copy embeds the user's name, roles and menus, so it is never kept
#: and never 304'd: an ETag over the user's id would vouch for stale roles.
SIGNED_IN_CACHE_CONTROL = "private, no-store"


def signed_in(request: Request) -> bool:
    return getattr(request.state, "user", None) is not None


def etag_for(
    article_id: int, updated_at: datetime | None, variant: str = "html", viewer: str = ""
) -> str:
    """Stable, short ETag derived from identity + last-modified time.

    Deliberately not a hash of the payload: the body is the biggest column in
    the table, and hashing it on every request would make a conditional GET cost
    more than an unconditional one.

    ``variant`` names the representation. One URL answers with a full HTML
    page or, for an in-app visit, Inertia's JSON; sharing a tag let a browser
    holding the page revalidate the JSON request, get a 304, and hand Inertia
    the cached HTML instead.

    ``viewer`` is :func:`viewer_key`, so a revalidation only 304s against a
    response built for the same UI language and the same signed-in user.
    """
    stamp = updated_at.isoformat() if updated_at is not None else ""
    key = f"{article_id}:{stamp}:{variant}:{viewer}"
    digest = hashlib.sha1(key.encode(), usedforsecurity=False).hexdigest()[:16]
    return f'W/"{digest}"'


def _user_key(user: object) -> str:
    """A stable token for the signed-in principal, never its raw identifier."""
    ident = next(
        (
            value
            for attr in ("id", "sub", "email")
            if (value := getattr(user, attr, None)) not in (None, "")
        ),
        None,
    )
    raw = str(ident) if ident is not None else repr(user)
    return "u:" + hashlib.sha1(raw.encode(), usedforsecurity=False).hexdigest()[:12]


def viewer_key(request: Request) -> str:
    """UI language + who is signed in — never the raw user identifier.

    A rendered page carries Inertia's shared props (``auth.user`` among them)
    and chrome in the visitor's language, so both are part of what was served.
    Pagebuilder's ``public_cache.viewer_key`` is the same function, and
    ``scripts/tests/test_helper_parity.py`` keeps it so.
    """
    user = getattr(request.state, "user", None)
    ui_locale = getattr(request.state, "locale", None) or ""
    who = "anon" if user is None else _user_key(user)
    return f"{ui_locale}:{who}"


def _host(app: Any) -> Any:
    return getattr(getattr(app.state, "sm", None), "settings", None)


def configured_origin(app: Any, settings: NewsSettings) -> str:
    """The configured origin, or ``""``: this module's ``public_base_url``, else
    on a single-tenant host the host's own ``public_base_url``. Not the host's on
    a multi-tenant host, where each organisation's site is its own host."""
    own = (settings.public_base_url or "").strip()
    if own or tenancy.mode_of(app) is not tenancy.TenancyMode.SINGLE:
        return own.rstrip("/")
    return str(getattr(_host(app), "public_base_url", "") or "").strip().rstrip("/")


def guessed(app: Any, settings: NewsSettings) -> bool:
    """True while absolute URLs come from the request's ``Host`` header (#355)."""
    return not configured_origin(app, settings)


def public_base_url(request: Request, settings: NewsSettings) -> str:
    """Resolve the public origin used to build absolute URLs.

    Prefer the configured origin (:func:`configured_origin`) — the deployment
    knows its public host — and only fall back to the inbound request for local
    development, a multi-tenant host (each organisation's site is its own host)
    and scenarios where the Host header is trustworthy. The client chooses that
    header, so while it is used :func:`apply_cache` adds ``Host`` to ``Vary``
    and :func:`warn_if_unset` says so at startup (#355). Always returned without
    a trailing slash so callers can concatenate path segments directly.
    """
    return configured_origin(request.app, settings) or (
        f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
    )


def warn_if_unset(app: Any, settings: NewsSettings, mode: tenancy.TenancyMode) -> bool:
    """Log once at startup when a production single-tenant host has no
    ``public_base_url`` (its own or the host's); returns whether it warned.
    Not on a multi-tenant host, where blank is right, nor in development or
    testing."""
    environment = getattr(_host(app), "environment", None)
    if not guessed(app, settings) or environment in NON_PROD_ENVIRONMENTS:
        return False
    if mode is not tenancy.TenancyMode.SINGLE:
        return False
    _log.warning(
        "news: neither news' public_base_url nor the host's public_base_url is set, so "
        "canonical, og:url, feed and sitemap links are built from each request's Host "
        "header, which the client chooses. Set either one on the Settings screen (e.g. "
        "https://example.com); until then public responses vary on Host"
    )
    return True


def absolute(request: Request, settings: NewsSettings, path: str) -> str:
    """An origin-qualified URL for a path this module already built."""
    return f"{public_base_url(request, settings)}{path}"


def absolute_article(
    request: Request, settings: NewsSettings, slug: str, locale: str | None = None
) -> str:
    """An article's own absolute address, in the language it is written in.

    The locale is not optional information here even though the parameter is: a
    slug identifies an article only within one language, so ``/news/budget`` and
    ``/de/news/budget`` are two documents. ``None`` means the site's default,
    which is the only thing an unqualified slug can mean.
    """
    return absolute(request, settings, public_article_path(slug, locale))


def cache_control(settings: NewsSettings) -> str:
    parts = [f"max-age={settings.public_cache_max_age}"]
    if settings.public_cache_swr > 0:
        parts.append(f"stale-while-revalidate={settings.public_cache_swr}")
    return "public, " + ", ".join(parts)


def listing_cache_control(settings: NewsSettings) -> str:
    """How long an archive page may be held.

    Shorter than an article's, and not configurable separately: an article
    changes only when someone republishes it, but every archive page changes the
    moment *any* article is published — so the number that is safe for one is
    too long for the other.
    """
    return f"public, max-age={min(settings.public_cache_max_age, 60)}"


def apply_cache(
    response: Response,
    request: Request,
    settings: NewsSettings,
    *,
    listing: bool = False,
    per_viewer: bool = False,
) -> Response:
    """Mark a public response shared-cacheable — keyed on whatever picks its tenant.

    On a multi-tenant host the tenant can come from the reader's session rather
    than the Host, so ``public`` alone would let a shared cache hand one
    tenant's page to another's reader; :func:`news.core.tenancy.vary_on_tenant` adds
    the fields that tell them apart. A single-tenant host gets no tenant
    ``Vary`` from here, and ``Host`` only while ``public_base_url`` is blank.

    ``per_viewer`` is for a rendered page (article, archive) rather than a feed
    or sitemap: it differs by visitor, so a signed-in reader's copy is
    ``private, no-store`` and every copy varies on :data:`PER_VIEWER_VARY` (#94).
    """
    if per_viewer and signed_in(request):
        response.headers["Cache-Control"] = SIGNED_IN_CACHE_CONTROL
    else:
        response.headers["Cache-Control"] = (
            listing_cache_control(settings) if listing else cache_control(settings)
        )
    # Every response here names the origin (canonical, og, feed, sitemap); a
    # guessed one is the client's Host, so a cache must key on it (#355).
    host = ("Host",) if guessed(request.app, settings) else ()
    extra = (PER_VIEWER_VARY if per_viewer else ()) + host
    if extra:
        listed = [f.strip() for f in response.headers.get("vary", "").split(",") if f.strip()]
        seen = {f.lower() for f in listed}
        response.headers["Vary"] = ", ".join(listed + [f for f in extra if f.lower() not in seen])
    return tenancy.vary_on_tenant(response, request)
