"""Cheap slot capability flags, with no key material or network activity."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from sm_ai import contracts
from sm_ai.core import services
from sm_ai.core.settings import AiSettings
from sm_ai.module import AiModule


@pytest.fixture(autouse=True)
def holder():
    live = services.install(services.AiServices(AiSettings()))
    yield live
    services.reset()


@pytest.mark.parametrize(
    "changes,expected",
    [
        ({}, {"chat": False, "fast": False, "vision": False, "embedding": False}),
        (
            {"chat_api_key": "sk-secret"},
            {"chat": True, "fast": True, "vision": True, "embedding": False},
        ),
        (
            {"chat_model": "", "chat_api_key": "sk-secret"},
            {"chat": False, "fast": False, "vision": False, "embedding": False},
        ),
        (
            {"chat_api_key": "enc:v2:broken"},
            {"chat": False, "fast": False, "vision": False, "embedding": False},
        ),
        (
            {"chat_provider": "openai_compatible", "chat_base_url": "https://local.example/v1"},
            {"chat": True, "fast": True, "vision": True, "embedding": False},
        ),
        (
            {"chat_provider": "openai_compatible"},
            {"chat": False, "fast": False, "vision": False, "embedding": False},
        ),
        (
            {
                "embedding_provider": "openai",
                "embedding_model": "embed",
                "embedding_api_key": "secret",
            },
            {"chat": False, "fast": False, "vision": False, "embedding": True},
        ),
        (
            {
                "embedding_provider": "anthropic",
                "embedding_model": "embed",
                "embedding_api_key": "secret",
            },
            {"chat": False, "fast": False, "vision": False, "embedding": False},
        ),
        (
            {
                "chat_api_key": "sk-secret",
                "fast_provider": "openai",
                "fast_model": "gpt-4o-mini",
            },
            {"chat": True, "fast": False, "vision": True, "embedding": False},
        ),
        (
            {
                "fast_provider": "openai",
                "fast_model": "gpt-4o-mini",
                "fast_api_key": "sk-fast",
            },
            {"chat": False, "fast": True, "vision": False, "embedding": False},
        ),
    ],
)
def test_status_validates_locally(holder, monkeypatch, changes, expected):
    import socket

    def no_network(*args, **kwargs):
        pytest.fail("status must not resolve DNS or construct a provider")

    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    monkeypatch.setattr(contracts, "resolve_model", no_network)
    holder.settings = AiSettings(**changes)
    assert contracts.status() == expected


async def test_registered_props_are_signed_in_only_and_follow_hot_reload(holder, monkeypatch):
    from simple_module_hosting.frontend._inertia_shared import merge_shared_prop_providers
    from sm_ai.metering import requests

    monkeypatch.setattr(requests, "register_meter", lambda app: None)
    app = FastAPI()
    await AiModule().on_startup(app)
    request = Request({"type": "http", "app": app, "headers": []})
    props = {}
    await merge_shared_prop_providers(app, request, props)
    assert "ai" not in props
    request.state.user = SimpleNamespace(id="u")
    await merge_shared_prop_providers(app, request, props)
    assert props["ai"] == {"chat": False, "fast": False, "vision": False, "embedding": False}
    holder.settings = AiSettings(chat_api_key="secret")
    fresh = {}
    await merge_shared_prop_providers(app, request, fresh)
    assert fresh["ai"] == {"chat": True, "fast": True, "vision": True, "embedding": False}
    request.state.user = None
    public = {}
    await merge_shared_prop_providers(app, request, public)
    assert "ai" not in public


@pytest.mark.parametrize("user", [None, SimpleNamespace(id="token", scopes=["ai:read"])])
def test_public_and_token_pages_never_read_settings(monkeypatch, user):
    from sm_ai.web import shared_props

    def forbidden():
        pytest.fail("anonymous pages must not read AI settings")

    monkeypatch.setattr(shared_props, "status", forbidden)
    request = Request({"type": "http", "app": FastAPI(), "headers": []})
    request.state.user = user
    assert shared_props.ai_shared_props(request) == {}


@pytest.mark.parametrize(
    "url,allowed,expected",
    [
        ("file:///tmp/model", False, False),
        ("http://127.0.0.1/v1", False, False),
        ("http://127.0.0.1/v1", True, True),
        ("https://gateway.example/v1", False, True),
    ],
)
def test_status_checks_urls_without_dns(holder, monkeypatch, url, allowed, expected):
    import socket

    def no_dns(*args, **kwargs):
        pytest.fail("status must not resolve DNS")

    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    holder.settings = AiSettings(
        chat_provider="openai_compatible",
        chat_base_url=url,
        allow_private_base_url=allowed,
    )
    assert contracts.status()["chat"] is expected


def test_status_can_decrypt_locally_without_exposing_the_key(holder, monkeypatch):
    from sm_ai.core import crypto

    monkeypatch.setenv("SM_SECRET_KEY", "test-encryption-secret")
    holder.settings = AiSettings(chat_api_key=crypto.encrypt_value("sk-secret"))
    assert contracts.status() == {"chat": True, "fast": True, "vision": True, "embedding": False}


def test_status_uses_worker_settings_without_a_web_holder(db):
    from tests.support.ai_worker_support import put

    services.reset()
    put(db, "sm_ai.chat_api_key", "secret")
    assert contracts.status() == {"chat": True, "fast": True, "vision": True, "embedding": False}
