"""The optional CAPTCHA (#101, design §5 step 6): off by default; when on, the
definition names the provider and its site key (never the secret), and a
submission is stored only once the provider vouches for its response — a
rejection is ``400 captcha_failed``, an unreachable provider ``503
captcha_unavailable``, and neither writes anything."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from sm_records.core.settings import RecordsSettings
from sm_records.public_submissions import captcha

from tests.support.captcha_provider import Provider
from tests.support.submissions_http import configure, contact_type, load, records_of, send

ON = {
    "public_submissions_captcha_provider": "turnstile",
    "public_submissions_captcha_site_key": "site-key-1",
    "public_submissions_captcha_secret": "secret-1",
}


async def test_off_by_default_the_definition_names_no_captcha(site, provider):
    assert RecordsSettings().public_submissions_captcha_provider == "none"
    await contact_type(site)
    assert (await load(site))["captcha"] is None
    assert (await send(site)).status_code == 202
    assert provider.asked == [], "no provider is called while the CAPTCHA is off"


async def test_the_definition_carries_the_site_key_never_the_secret(site, provider):
    configure(site, **ON)
    await contact_type(site)
    shown = await load(site)
    assert shown["captcha"] == {"provider": "turnstile", "site_key": "site-key-1"}
    assert "secret-1" not in str(shown)


@pytest.mark.parametrize(
    ("provider_name", "url"),
    [
        ("turnstile", "https://challenges.cloudflare.com/turnstile/v0/siteverify"),
        ("hcaptcha", "https://api.hcaptcha.com/siteverify"),
    ],
)
async def test_a_vouched_response_is_stored(site, provider, provider_name, url):
    configure(site, **{**ON, "public_submissions_captcha_provider": provider_name})
    await contact_type(site)
    assert (await send(site, captcha_response="good")).status_code == 202
    assert len(await records_of(site)) == 1
    ((asked, form),) = provider.asked
    assert asked == url
    assert form["secret"] == ["secret-1"] and form["response"] == ["good"]


async def test_a_rejected_or_missing_response_is_captcha_failed(site, provider):
    configure(site, **ON)
    await contact_type(site)
    for extra in ({"captcha_response": "bad"}, {}, {"captcha_response": "x" * 9000}):
        refused = await send(site, **extra)
        assert refused.status_code == 400, refused.text
        assert refused.json()["code"] == "captcha_failed"
    assert len(provider.asked) == 1, "only a plausible response is sent to the provider"
    assert await records_of(site) == []


@pytest.mark.parametrize(
    "fake",
    [
        Provider(status=502),
        Provider(body="not json"),
        Provider(body="[1]"),
        # A vouching answer too large to be one is not read, let alone trusted.
        Provider(body='{"success": true, "pad": "' + "x" * 70_000 + '"}'),
    ],
)
async def test_an_unreachable_provider_fails_closed(site, monkeypatch, fake):
    monkeypatch.setattr(
        captcha,
        "client_factory",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)),
    )
    configure(site, **ON)
    await contact_type(site)
    refused = await send(site, captcha_response="good")
    assert refused.status_code == 503, refused.text
    assert refused.json()["code"] == "captcha_unavailable"
    assert refused.headers["cache-control"] == "no-store"
    assert await records_of(site) == []


async def test_a_timeout_fails_closed(site, monkeypatch):
    def hang(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("too slow", request=request)

    monkeypatch.setattr(
        captcha,
        "client_factory",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(hang)),
    )
    configure(site, **ON)
    await contact_type(site)
    refused = await send(site, captcha_response="good")
    assert refused.status_code == 503 and refused.json()["code"] == "captcha_unavailable"


async def test_a_half_configured_captcha_refuses_rather_than_protects_nothing(site, provider):
    configure(site, **{**ON, "public_submissions_captcha_secret": ""})
    await contact_type(site)
    refused = await send(site, captcha_response="good")
    assert refused.status_code == 503
    assert provider.asked == []


async def test_a_honeypot_hit_is_dropped_before_the_provider_is_asked(site, provider):
    configure(site, **ON)
    await contact_type(site)
    assert (await send(site, hp="bot")).status_code == 202
    assert provider.asked == [] and await records_of(site) == []


def test_csp_sources_contributes_frame_and_connect_for_active_provider():
    """Active provider contributes frame-src and connect-src to the host CSP (#409)."""
    from simple_module_core.web.csp import CspSourceRegistry
    from simple_module_hosting.pipeline._csp_dynamic import DynamicCsp
    from sm_records.module import RecordsModule

    def app(settings: RecordsSettings | None) -> SimpleNamespace:
        services = None if settings is None else SimpleNamespace(settings=settings)
        return SimpleNamespace(state=SimpleNamespace(sm_records=services))

    assert list(captcha.csp_sources(app(None))) == []
    assert list(captcha.csp_sources(app(RecordsSettings()))) == []

    turnstile = list(captcha.csp_sources(app(RecordsSettings(**ON))))
    assert turnstile == [
        ("frame-src", "https://challenges.cloudflare.com"),
        ("connect-src", "https://challenges.cloudflare.com"),
    ]

    hcaptcha = list(
        captcha.csp_sources(
            app(RecordsSettings(**{**ON, "public_submissions_captcha_provider": "hcaptcha"}))
        )
    )
    assert hcaptcha == [
        ("frame-src", "https://hcaptcha.com"),
        ("frame-src", "https://*.hcaptcha.com"),
        ("connect-src", "https://hcaptcha.com"),
        ("connect-src", "https://*.hcaptcha.com"),
    ]

    base = "default-src 'self'; child-src 'self' blob:; connect-src 'self'"
    registry = CspSourceRegistry()
    RecordsModule().register_csp_sources(registry)
    dynamic = DynamicCsp(base, registry)
    policy = dynamic.policy_for(app(RecordsSettings(**ON)))
    assert "frame-src 'self' blob: https://challenges.cloudflare.com" in policy
    assert "connect-src 'self' https://challenges.cloudflare.com" in policy
    assert dynamic.policy_for(app(RecordsSettings())) == base


def test_the_csp_warning_flags_loading_directives_in_public_csp():
    on = RecordsSettings(**ON)

    def app(csp: str | None) -> SimpleNamespace:
        services = (
            None if csp is None else SimpleNamespace(settings=SimpleNamespace(public_csp=csp))
        )
        return SimpleNamespace(state=SimpleNamespace(pagebuilder=services))

    # script-src / default-src in public_csp always warns because public_csp
    # cannot carry the per-request nonce (#409).
    warning = captcha.csp_warning(app("script-src 'self'"), on)
    assert warning is not None and "challenges.cloudflare.com" in warning and "nonce" in warning
    even_with_host = "script-src 'self' https://challenges.cloudflare.com"
    assert captcha.csp_warning(app(even_with_host), on) is not None

    # frame-src / connect-src without the host warns; with the host passes.
    frame_warn = captcha.csp_warning(app("frame-src 'self'"), on)
    assert frame_warn is not None and "challenges.cloudflare.com" in frame_warn
    allowed_frame = "frame-src 'self' https://challenges.cloudflare.com"
    assert captcha.csp_warning(app(allowed_frame), on) is None
    mixed = "frame-src https://challenges.cloudflare.com; connect-src 'none'"
    assert captcha.csp_warning(app(mixed), on) is not None

    assert captcha.csp_warning(app(None), on) is None, "no pagebuilder, no CSP to check"
    assert captcha.csp_warning(app("frame-ancestors 'none'"), on) is None, "cannot block it"
    assert captcha.csp_warning(app("script-src 'self'"), RecordsSettings()) is None


def test_the_csp_is_asked_through_pagebuilders_contract(monkeypatch):
    """Through ``pagebuilder.contracts.site.public_csp``, never ``app.state`` (#336);
    without pagebuilder installed there is nothing to check."""
    site = pytest.importorskip("pagebuilder.contracts.site")
    on = RecordsSettings(**ON)
    asked: list[object] = []
    monkeypatch.setattr(site, "public_csp", lambda app: asked.append(app) or "script-src 'self'")
    marker = SimpleNamespace(state=SimpleNamespace())
    warning = captcha.csp_warning(marker, on)
    assert warning is not None and "challenges.cloudflare.com" in warning
    assert asked == [marker]
    monkeypatch.setattr(captcha, "_PAGEBUILDER_SITE", "pagebuilder.contracts.not_there")
    assert captcha.csp_warning(marker, on) is None


def test_the_secret_is_masked_on_the_settings_screen():
    from simple_module_core.settings.secret_fields import conceals_secret

    assert conceals_secret("public_submissions_captcha_secret", "secret-1")


async def test_a_compressed_answer_is_refused_unread(site, monkeypatch):
    """The provider is asked for an identity answer and read raw, so a small
    compressed body cannot expand past the bound before it is counted."""
    import gzip

    fake = Provider(body=gzip.compress(b'{"success": true}'), headers={"content-encoding": "gzip"})
    monkeypatch.setattr(
        captcha,
        "client_factory",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)),
    )
    configure(site, **ON)
    await contact_type(site)
    refused = await send(site, captcha_response="good")
    assert refused.status_code == 503 and refused.json()["code"] == "captcha_unavailable"
    assert fake.encodings == ["identity"]


class _Chunks(httpx.AsyncByteStream):
    """An answer arriving in the given chunks, recording how many were read."""

    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks
        self.read = 0

    async def __aiter__(self):
        for chunk in self.chunks:
            self.read += 1
            yield chunk


@pytest.mark.parametrize(("extra", "status"), [(0, 202), (1, 503)])
async def test_the_answer_bound_is_exact_and_checked_before_buffering(
    site, monkeypatch, extra, status
):
    """A verdict exactly at the bound is read; one byte more is refused as the
    chunk that would cross it arrives — before it is buffered."""
    head = b'{"success": true, "pad": "'
    tail = b'"}'
    pad = captcha.MAX_ANSWER_BYTES - len(head) - len(tail) + extra
    body = head + b"x" * pad + tail
    trailing = (b"never read",) if extra else ()
    stream = _Chunks(body[:10], body[10:], *trailing)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=stream)

    monkeypatch.setattr(
        captcha,
        "client_factory",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    configure(site, **ON)
    await contact_type(site)
    answer = await send(site, captcha_response="good")
    assert answer.status_code == status, answer.text
    if status == 503:
        assert stream.read == 2, "refused at the crossing chunk, the rest unread"


@pytest.mark.parametrize(
    ("csp", "expected"),
    [
        ("frame-ancestors 'none'", False),
        ("", False),
        ("  ;; ", False),
        ("img-src 'self'", False),
        ("x-script-src 'self'", False),
        ("script-src-attr 'none'", False),
        ("frame-ancestors 'none'; DEFAULT-SRC 'self'", True),
        ("  Script-Src\t'self' ", True),
        ("img-src 'self';frame-src 'self'", True),
        ("child-src 'self'", True),
    ],
)
def test_only_a_script_or_frame_directive_can_block_the_widget(csp, expected):
    assert captcha._governs_loading(csp) is expected
