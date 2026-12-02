"""Build Pydantic AI model / embedder objects from AiSettings.

Pure construction — no network I/O. Provider and auth failures surface in the
consumer's ``agent.run()`` where they belong. Objects are built per call:
construction is cheap, pydantic-ai's shared HTTP client keeps pooling, and a
settings save applies on the very next call.

A slot with a base URL gets the HTTP client ``base_url.http_client_for``
returns: one pinned to the URL's validated public address, unless
``allow_private_base_url`` is on (#347). Every SDK here takes it as
``http_client``, so the guard holds for each provider alike.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sm_ai.connections.base_url import http_client_for
from sm_ai.contracts.errors import AiNotConfiguredError
from sm_ai.core import constants, crypto

if TYPE_CHECKING:
    from pydantic_ai import Embedder
    from pydantic_ai.models import Model

    from sm_ai.core.settings import AiSettings


def effective_chat_slot(settings: AiSettings, tier: constants.ModelTier) -> str:
    """Resolve ``fast``/``vision`` to ``chat`` when both provider and model are blank."""
    if (
        tier in constants.OPTIONAL_CHAT_TIERS
        and not getattr(settings, f"{tier}_provider").strip()
        and not getattr(settings, f"{tier}_model").strip()
    ):
        return constants.SLOT_CHAT
    return tier


def slot_inputs(
    settings: AiSettings,
    slot: str,
    allowed: tuple[str, ...],
    model_override: str | None = None,
    *,
    require_model: bool = True,
) -> tuple[str, str, str, str]:
    """Validate one slot's settings; returns (provider_id, model, key, base_url).

    The single validation path for all slots — provider membership, model
    presence, key decryption, and the openai_compatible base_url requirement
    (with the placeholder-key substitution) live here once.
    """
    provider_id = getattr(settings, f"{slot}_provider").strip().lower()
    if not provider_id and slot in (constants.SLOT_EMBEDDING, *constants.OPTIONAL_CHAT_TIERS):
        raise AiNotConfiguredError(f"{slot}_provider", f"The {slot} slot is not configured.")
    if provider_id not in allowed:
        hint = (
            "Anthropic does not offer an embeddings API."
            if slot == constants.SLOT_EMBEDDING and provider_id == constants.PROVIDER_ANTHROPIC
            else f"Unknown provider {provider_id!r}; expected one of {', '.join(allowed)}."
        )
        raise AiNotConfiguredError(f"{slot}_provider", hint)
    model = (model_override or getattr(settings, f"{slot}_model")).strip()
    # Discovery asks precisely because the model is missing or unknown.
    if not model and require_model:
        raise AiNotConfiguredError(f"{slot}_model")

    key = crypto.decrypt_value(getattr(settings, f"{slot}_api_key"), f"{slot}_api_key")
    base_url = getattr(settings, f"{slot}_base_url").strip()

    if provider_id == constants.PROVIDER_OPENAI_COMPATIBLE:
        if not base_url:
            raise AiNotConfiguredError(
                f"{slot}_base_url",
                "The openai_compatible provider needs the server's /v1 URL.",
            )
        # vLLM and friends ignore the key but the protocol wants a value.
        key = key or constants.PLACEHOLDER_API_KEY
    elif not key:
        raise AiNotConfiguredError(f"{slot}_api_key")
    return provider_id, model, key, base_url


def build_chat_model(
    settings: AiSettings,
    model_name: str | None = None,
    *,
    tier: constants.ModelTier = constants.SLOT_CHAT,
    max_retries: int | None = None,
    fallback: bool = True,
) -> Model:
    """A ready chat model for the configured provider and tier.

    ``tier`` selects ``chat``, ``fast``, or ``vision``; when ``fallback=True``
    (default) and ``fast``/``vision`` has both provider and model blank, it
    transparently falls back to ``chat``.
    ``model_name`` overrides the configured name for same-endpoint
    multi-model setups (e.g. a vision and a text model on one vLLM server).
    ``max_retries`` sets the provider SDK's own transport retries (``None``:
    the SDK default). A caller that meters each call passes ``0``, so one
    charge is at most one provider request.
    """
    slot = effective_chat_slot(settings, tier) if fallback else tier
    provider_id, name, key, base_url = slot_inputs(
        settings, slot, constants.CHAT_PROVIDERS, model_name
    )
    endpoint = _endpoint_kwargs(settings, slot, base_url)

    if provider_id in (constants.PROVIDER_OPENAI, constants.PROVIDER_OPENAI_COMPATIBLE):
        return _openai_chat(name, endpoint, key, max_retries)

    if provider_id == constants.PROVIDER_ANTHROPIC:
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider

        provider = AnthropicProvider(api_key=key, **endpoint)
        if max_retries is not None:
            client = provider.client.with_options(max_retries=max_retries)
            provider = AnthropicProvider(anthropic_client=client)
        return AnthropicModel(name, provider=provider)

    # google — GoogleProvider wires base_url into the genai client's
    # http_options, so a gateway override routes exactly like the other
    # providers' plain kwarg.
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.providers.google import GoogleProvider

    kwargs: dict = dict(endpoint)
    if max_retries is not None:  # genai counts attempts, the first included
        from google.genai.types import HttpRetryOptions

        kwargs["retry_options"] = HttpRetryOptions(attempts=max_retries + 1)
    return GoogleModel(name, provider=GoogleProvider(api_key=key, **kwargs))


def _endpoint_kwargs(settings: AiSettings, slot: str, base_url: str) -> dict[str, Any]:
    """``base_url`` and ``http_client`` for a provider, each only when set."""
    if not base_url:
        return {}
    client = http_client_for(settings, slot, base_url)
    return {"base_url": base_url, **({"http_client": client} if client is not None else {})}


def _openai_chat(
    name: str, endpoint: dict[str, Any], key: str, max_retries: int | None = None
) -> Model:
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider

    provider = OpenAIProvider(api_key=key, **endpoint)
    if max_retries is not None:  # a copy sharing the pooled HTTP client
        provider = OpenAIProvider(
            openai_client=provider.client.with_options(max_retries=max_retries)
        )
    return OpenAIChatModel(name, provider=provider)


def build_embedder(settings: AiSettings) -> Embedder:
    """A ready ``Embedder`` for the configured embedding slot."""
    from pydantic_ai import Embedder

    provider_id, name, key, base_url = slot_inputs(
        settings, constants.SLOT_EMBEDDING, constants.EMBEDDING_PROVIDERS
    )
    endpoint = _endpoint_kwargs(settings, constants.SLOT_EMBEDDING, base_url)

    if provider_id in (constants.PROVIDER_OPENAI, constants.PROVIDER_OPENAI_COMPATIBLE):
        return Embedder(_openai_embedding(name, endpoint, key))

    from pydantic_ai.embeddings.google import GoogleEmbeddingModel
    from pydantic_ai.providers.google import GoogleProvider

    return Embedder(GoogleEmbeddingModel(name, provider=GoogleProvider(api_key=key, **endpoint)))


def _openai_embedding(name: str, endpoint: dict[str, Any], key: str):
    from pydantic_ai.embeddings.openai import OpenAIEmbeddingModel
    from pydantic_ai.providers.openai import OpenAIProvider

    return OpenAIEmbeddingModel(name, provider=OpenAIProvider(api_key=key, **endpoint))
