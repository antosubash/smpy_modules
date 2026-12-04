"""Tests for ``sm_chat.contracts`` provider registry."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from pydantic_ai.toolsets import FunctionToolset
from sm_ai.contracts import ToolPolicy
from sm_chat.contracts import (
    ChatContext,
    ChatProvider,
    clear_chat_providers,
    get_chat_provider,
    list_chat_providers,
    register_chat_provider,
)


def _make_provider(provider_id: str, title: str = "Demo") -> ChatProvider:
    toolset: FunctionToolset[ChatContext] = FunctionToolset()
    return ChatProvider(
        id=provider_id,
        title=title,
        instructions="Demo instructions",
        toolset=toolset,
        policies={"ping": ToolPolicy(permissions=("demo.view",))},
    )


def test_register_and_list_startup_order_independent() -> None:
    app = FastAPI()
    assert list_chat_providers(app) == ()
    assert get_chat_provider(app, "alpha") is None

    alpha = _make_provider("alpha", "Alpha")
    beta = _make_provider("beta", "Beta")
    register_chat_provider(app, alpha)
    register_chat_provider(app, beta)

    assert list_chat_providers(app) == (alpha, beta)
    assert get_chat_provider(app, "alpha") is alpha
    assert get_chat_provider(app, "beta") is beta


def test_duplicate_registration_rejected_unless_replace() -> None:
    app = FastAPI()
    first = _make_provider("news", "News v1")
    second = _make_provider("news", "News v2")
    register_chat_provider(app, first)

    with pytest.raises(ValueError, match="already registered"):
        register_chat_provider(app, second)

    register_chat_provider(app, second, replace=True)
    assert get_chat_provider(app, "news") is second
    assert list_chat_providers(app) == (second,)


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "News",
        "1news",
        "-news",
        "news.extra",
        "news space",
        "alpha__beta",
        "news_",
        "news-",
        "news\n",
        "a" * 49,
    ],
)
def test_invalid_provider_id_rejected(bad_id: str) -> None:
    app = FastAPI()
    with pytest.raises(ValueError, match="Invalid chat provider id"):
        register_chat_provider(app, _make_provider(bad_id))


def test_clear_chat_providers_empties_registry() -> None:
    app = FastAPI()
    register_chat_provider(app, _make_provider("events", "Events"))
    clear_chat_providers(app)
    assert list_chat_providers(app) == ()
    assert get_chat_provider(app, "events") is None
