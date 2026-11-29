"""Local capability flags; no provider construction, DNS or key material in output."""

from __future__ import annotations

from typing import TypedDict

from sm_ai.contracts.errors import AiError


class AiStatus(TypedDict):
    chat: bool
    embedding: bool


def status() -> AiStatus:
    """Whether each slot has usable local connection settings.

    This is a UI hint, not a connectivity, model-support or quota probe. Host
    settings hot reload and the worker settings cache apply as for resolution.
    """
    from sm_ai.connections.resolve import slot_inputs
    from sm_ai.core import constants, services
    from sm_ai.core.url_safety import (
        UnsafeURLError,
        check_url,
        is_public_address,
        literal_address,
    )

    settings = services.current_settings()

    def configured(slot: str, providers: tuple[str, ...]) -> bool:
        try:
            _, _, _, url = slot_inputs(settings, slot, providers)
            if url:
                host, _ = check_url(url)
                address = literal_address(host)
                if (
                    not settings.allow_private_base_url
                    and address is not None
                    and not is_public_address(address)
                ):
                    return False
        except (AiError, UnsafeURLError, RuntimeError):
            return False
        return True

    return {
        "chat": configured(constants.SLOT_CHAT, constants.CHAT_PROVIDERS),
        "embedding": configured(constants.SLOT_EMBEDDING, constants.EMBEDDING_PROVIDERS),
    }
