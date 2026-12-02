"""Local capability flags; no provider construction, DNS or key material in output."""

from __future__ import annotations

from typing import TypedDict

from sm_ai.contracts.errors import AiError


class AiStatus(TypedDict):
    chat: bool
    fast: bool
    vision: bool
    embedding: bool


def status() -> AiStatus:
    """Whether each slot has usable local connection settings.

    ``fast`` and ``vision`` report effective availability, including automatic
    fallback to ``chat`` when neither their provider nor model is set.
    This is a UI hint, not a connectivity, model-support or quota probe. Host
    settings hot reload and the worker settings cache apply as for resolution.
    """
    from sm_ai.connections.resolve import effective_chat_slot, slot_inputs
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

    chat = configured(constants.SLOT_CHAT, constants.CHAT_PROVIDERS)
    fast_slot = effective_chat_slot(settings, constants.SLOT_FAST)
    vision_slot = effective_chat_slot(settings, constants.SLOT_VISION)
    return {
        "chat": chat,
        "fast": chat
        if fast_slot == constants.SLOT_CHAT
        else configured(fast_slot, constants.CHAT_PROVIDERS),
        "vision": chat
        if vision_slot == constants.SLOT_CHAT
        else configured(vision_slot, constants.CHAT_PROVIDERS),
        "embedding": configured(constants.SLOT_EMBEDDING, constants.EMBEDDING_PROVIDERS),
    }
