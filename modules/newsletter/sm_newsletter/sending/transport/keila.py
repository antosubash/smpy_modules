"""Keila API v1 mail transport for transactional campaign sends."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx

from sm_newsletter.core.errors import KeilaAuthError, KeilaNotConfigured, KeilaUnavailable
from sm_newsletter.keila.client import KeilaClient
from sm_newsletter.keila.config import ResolvedKeilaConfig
from sm_newsletter.keila.types import KeilaClientError, KeilaHttpUnavailable
from sm_newsletter.sending.transport.base import DeliveryResult, TransportSession
from sm_newsletter.sending.transport.message import OutgoingMessage, envelope_address

KEILA_CONTACT_ID_HEADER = "X-Keila-Contact-Id"


class KeilaTransport:
    """Delivers messages through Keila's ``POST /api/v1/messages`` endpoint."""

    name = "keila"
    supports_list_unsubscribe = False

    def __init__(
        self,
        base_url: str,
        api_key: str,
        sender_id: str,
        *,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url
        self._api_key = api_key
        self._sender_id = sender_id
        self._http_transport = http_transport

    @classmethod
    def from_config(
        cls,
        cfg: ResolvedKeilaConfig,
        *,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> KeilaTransport:
        if not (cfg.effective_base_url and cfg.api_key and cfg.sender_id):
            raise KeilaNotConfigured()
        return cls(
            base_url=cfg.effective_base_url,
            api_key=cfg.api_key,
            sender_id=cfg.sender_id,
            http_transport=http_transport,
        )

    def __repr__(self) -> str:
        return f"KeilaTransport(base_url={self._base_url!r}, sender_id={self._sender_id!r})"

    @asynccontextmanager
    async def session(self) -> AsyncIterator[TransportSession]:
        async with KeilaClient(
            self._base_url, self._api_key, transport=self._http_transport
        ) as client:
            yield _KeilaSession(client, self._sender_id)


class _KeilaSession:
    def __init__(self, client: KeilaClient, sender_id: str) -> None:
        self._client = client
        self._sender_id = sender_id

    async def send(self, msg: OutgoingMessage) -> DeliveryResult:
        contact_id = msg.headers.get(KEILA_CONTACT_ID_HEADER) or None
        recipient_email = None if contact_id else envelope_address(msg.to)
        try:
            res = await self._client.send_message(
                self._sender_id,
                msg.subject,
                msg.html,
                msg.text,
                contact_id=contact_id,
                recipient_email=recipient_email,
            )
        except ValueError:
            return DeliveryResult("rejected", None, "invalid message recipient")
        except KeilaAuthError:
            return DeliveryResult("failed", 403, "Keila authentication failed", "auth")
        except KeilaHttpUnavailable as exc:
            return DeliveryResult("failed", exc.status_code, exc.detail, "data")
        except KeilaClientError as exc:
            return DeliveryResult("rejected", exc.status_code, exc.detail, "data")
        except KeilaUnavailable as exc:
            if isinstance(exc.__cause__, httpx.ReadTimeout):
                return DeliveryResult("unknown", None, "Keila read timed out", "data")
            return DeliveryResult("failed", None, exc.detail, "connect")
        return DeliveryResult("accepted", res.status_code, res.message_id or "accepted", "data")
