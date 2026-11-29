"""The optional CAPTCHA on website submissions (#101, design §5 step 6).

Off by default (``public_submissions_captcha_provider = "none"``): the
honeypot, the signed form token, its minimum fill time and the rate limits
already stop the bulk of form spam, and a CAPTCHA costs every visitor. An
operator under a targeted flood turns on Cloudflare Turnstile or hCaptcha on
the Settings screen; both are verified the same way, by a form ``POST`` of
the secret and the widget's response to the provider's ``siteverify``
endpoint, which answers ``{"success": true|false}``.

It runs after the token and before anything is written, and it **fails
closed**: a response the provider rejects is ``400 captcha_failed``, and a
provider that cannot be reached (timeout, 5xx, an answer that is not JSON) is
``503 captcha_unavailable`` — never a submission let through unverified. A
provider that is configured without both keys is treated as unreachable for
the same reason, and the definition leaves the widget out
(:func:`public_config`), so a half-configured CAPTCHA refuses rather than
silently protects nothing. The secret is stored encrypted
(:mod:`.captcha_secret`, #350) and decrypted here, per check; one no known key
opens is ``503 captcha_unavailable`` too.

The widget's script loads dynamically from the already-nonce'd app bundle
(propagating the page nonce where present), which the host's nonce-based
``Content-Security-Policy`` (``'strict-dynamic'``) allows without host entries
in ``script-src``. :func:`csp_sources` contributes the provider's ``frame-src``
and ``connect-src`` origins to the host's CSP whenever a provider is enabled.
Pagebuilder's ``public_csp`` is an *additional* header that cannot carry the
per-request nonce, so :func:`csp_warning` warns at startup if it defines
loading directives (asking ``pagebuilder.contracts.site``, #336, #409).
"""

from __future__ import annotations

import importlib
import json
import logging
from collections.abc import Callable, Iterable
from typing import Any, Final

import httpx

from sm_records.core import constants
from sm_records.core.settings import RecordsSettings
from sm_records.public_submissions import captcha_secret
from sm_records.public_submissions.errors import SubmissionRefused

__all__ = [
    "PROVIDERS",
    "TIMEOUT_SECONDS",
    "csp_sources",
    "csp_warning",
    "public_config",
    "verify",
]

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS: Final = 5.0
_PAGEBUILDER_SITE: Final = "pagebuilder.contracts.site"
_CSP_DIRECTIVES: Final[tuple[str, ...]] = ("frame-src", "connect-src")

PROVIDERS: Final[dict[str, dict[str, Any]]] = {
    "turnstile": {
        "verify": "https://challenges.cloudflare.com/turnstile/v0/siteverify",
        "host": "challenges.cloudflare.com",
        "csp_origins": ("https://challenges.cloudflare.com",),
    },
    "hcaptcha": {
        "verify": "https://api.hcaptcha.com/siteverify",
        "host": "hcaptcha.com",
        "csp_origins": ("https://hcaptcha.com", "https://*.hcaptcha.com"),
    },
}
"""Each provider's verify endpoint, host, and origins contributed to the host's
``frame-src`` and ``connect-src`` CSP directives."""

MAX_RESPONSE_LEN: Final = 8192
"""A Turnstile response is at most 2048 characters and an hCaptcha one a few
thousand; far longer is not one (the body cap bounds it anyway)."""

MAX_ANSWER_BYTES: Final = 64 * 1024
"""The most of a provider's answer that is read: a verdict is a few hundred
bytes, so a larger one is refused (fails closed) rather than buffered."""

client_factory: Callable[[], httpx.AsyncClient] = lambda: httpx.AsyncClient(  # noqa: E731
    timeout=TIMEOUT_SECONDS
)
"""How a verification client is made — a seam for tests, which swap in an
``httpx.MockTransport`` rather than reaching a provider."""


def _provider(settings: RecordsSettings) -> str | None:
    name = settings.public_submissions_captcha_provider
    return name if name in PROVIDERS else None


def public_config(settings: RecordsSettings) -> dict[str, str] | None:
    """What the form needs to render the widget — the provider and its public
    site key — or ``None`` when no CAPTCHA is in use. The secret never leaves
    the server."""
    provider = _provider(settings)
    site_key = settings.public_submissions_captcha_site_key.strip()
    if provider is None or not site_key:
        return None
    return {"provider": provider, "site_key": site_key}


def enforced(settings: RecordsSettings) -> bool:
    """Whether a visitor can be asked to solve a CAPTCHA at all: a known provider *and* a site key.
    The same test the form's widget uses (:func:`public_config`), so the submit path's order of
    charges and the form agree. A provider named without its key is not enforced here; ``verify``
    still fails closed (503) for it."""
    return public_config(settings) is not None


async def verify(settings: RecordsSettings, response: str | None, remote_ip: str) -> None:
    """Refuse the submission unless the provider vouches for ``response``.
    A no-op while no provider is configured."""
    provider = _provider(settings)
    if provider is None:
        return
    try:
        secret = captcha_secret.secret(settings)
    except Exception as exc:
        # Unreadable, no secret key, a malformed SM_SECRET_KEY_PREVIOUS, or an
        # OS/import error reading it: all fail closed as 503, never a 500. The
        # field name and the error's type only — never a message, which might
        # echo the stored value — and no chained cause for the same reason.
        logger.error(
            "records: the stored %s cannot be decrypted (%s); refusing",
            captcha_secret.FIELD,
            type(exc).__name__,
        )
        raise SubmissionRefused("captcha_unavailable", "the CAPTCHA could not be checked") from None
    if not secret or not settings.public_submissions_captcha_site_key.strip():
        logger.error("records: the %s CAPTCHA has no site key or secret; refusing", provider)
        raise SubmissionRefused("captcha_unavailable", "the CAPTCHA could not be checked")
    if not response or len(response) > MAX_RESPONSE_LEN:
        raise SubmissionRefused("captcha_failed", "complete the CAPTCHA and send the form again")
    form: dict[str, Any] = {"secret": secret, "response": response}
    if remote_ip and remote_ip != "unknown":  # ``abuse.client_ip``'s "no client" placeholder
        form["remoteip"] = remote_ip
    try:
        async with (
            client_factory() as client,
            client.stream(
                "POST",
                PROVIDERS[provider]["verify"],
                data=form,
                headers={"Accept-Encoding": "identity"},
            ) as answer,
        ):
            answer.raise_for_status()
            # Raw bytes, unencoded as asked: a decoded stream could expand a
            # small compressed answer far past the bound before it is counted.
            encoding = answer.headers.get("content-encoding", "identity").strip().lower()
            if encoding not in ("", "identity"):
                raise ValueError(f"the provider answered with {encoding!r}, not identity")
            body = bytearray()
            async for piece in answer.aiter_raw():
                # Checked before appending: the buffer never holds more than
                # the bound, however large one chunk is.
                if len(body) + len(piece) > MAX_ANSWER_BYTES:
                    raise ValueError("the provider's answer is too large")
                body += piece
        success = json.loads(bytes(body)).get("success") is True
    except (httpx.HTTPError, httpx.StreamError, ValueError, AttributeError) as exc:
        logger.warning("records: the %s CAPTCHA could not be verified: %s", provider, exc)
        raise SubmissionRefused(
            "captcha_unavailable", "the CAPTCHA could not be checked; try again shortly"
        ) from exc
    if not success:
        raise SubmissionRefused("captcha_failed", "complete the CAPTCHA and send the form again")


def csp_sources(app: Any) -> Iterable[tuple[str, str]]:
    """Contribute the active CAPTCHA provider's ``frame-src`` and ``connect-src``
    origins to the host's CSP (#409). The widget's ``<script>`` itself is loaded
    dynamically under the host's nonce CSP (``'strict-dynamic'``)."""
    services = getattr(getattr(app, "state", None), constants.PACKAGE, None)
    settings = getattr(services, "settings", None)
    if settings is None:
        return []
    provider = _provider(settings)
    if provider is None:
        return []
    origins: tuple[str, ...] = PROVIDERS[provider]["csp_origins"]
    return [(directive, origin) for directive in _CSP_DIRECTIVES for origin in origins]


def _pagebuilder_csp(app: Any) -> str | None:
    """Pagebuilder's public CSP through its contract (the optional ``pagebuilder``
    extra); ``None`` without pagebuilder, mounted or installed, or without a policy."""
    try:
        site = importlib.import_module(_PAGEBUILDER_SITE)
    except ImportError:
        return None
    return site.public_csp(app)


_LOADING_DIRECTIVES = frozenset(
    {"default-src", "script-src", "script-src-elem", "frame-src", "child-src", "connect-src"}
)
_SCRIPT_DIRECTIVES = frozenset({"default-src", "script-src", "script-src-elem"})


def _parse_csp(csp: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for part in csp.split(";"):
        tokens = part.strip().split(None, 1)
        if not tokens:
            continue
        name = tokens[0].lower()
        if name not in parsed:
            parsed[name] = tokens[1] if len(tokens) > 1 else ""
    return parsed


def _governs_loading(csp: str) -> bool:
    """Whether ``csp`` can block the widget: only a script, frame, or connect directive can.
    A policy of ``frame-ancestors`` alone (pagebuilder's default) cannot."""
    return bool(_parse_csp(csp).keys() & _LOADING_DIRECTIVES)


def csp_warning(app: Any, settings: RecordsSettings) -> str | None:
    """Warn when a CAPTCHA is on and pagebuilder's ``public_csp`` defines loading
    directives that would conflict with the host's nonce CSP or block the widget (#409).

    Pagebuilder's ``public_csp`` is enforced *beside* the host's own policy and
    cannot carry the per-request nonce. Keeping it to ``frame-ancestors`` lets
    the host's nonce CSP (``'strict-dynamic'``) and :func:`csp_sources` handle
    the widget cleanly.
    """
    provider = _provider(settings)
    if provider is None:
        return None
    csp = _pagebuilder_csp(app)
    if csp is None:
        return None
    directives = _parse_csp(csp)
    if not (directives.keys() & _LOADING_DIRECTIVES):
        return None
    host = PROVIDERS[provider]["host"]
    if directives.keys() & _SCRIPT_DIRECTIVES:
        return (
            f"records: the {provider} CAPTCHA is on, and pagebuilder's public_csp defines "
            f"script/default-src directives that cannot carry the per-request nonce; remove "
            f"loading directives from public_csp (keep only frame-ancestors) — the host's "
            f"nonce CSP ('strict-dynamic') and records' CSP provider already allow {host}"
        )
    frame_val = directives.get("frame-src", directives.get("child-src"))
    connect_val = directives.get("connect-src")
    effective = [v for v in (frame_val, connect_val) if v is not None]
    if effective and all(host in val for val in effective):
        return None
    return (
        f"records: the {provider} CAPTCHA is on, but pagebuilder's public_csp restricts "
        f"frame/connect loading without allowing {host}; remove loading directives from "
        f"public_csp (keep only frame-ancestors) so records' CSP provider can allow {host}"
    )
