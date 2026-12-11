"""Validate browser topic names and authorize them within the request."""

import logging
import re
from collections.abc import Mapping
from typing import Literal, NamedTuple

from fastapi import Request
from simple_module_core.access.permissions import grants
from simple_module_hosting.auth.permissions import ensure_resolved_permissions
from simple_module_hosting.auth.resource_deps import resource_principal

from sm_realtime.contracts import ChannelSpec

logger = logging.getLogger(__name__)
_CHANNEL = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
_KEY = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_MAX_TOPICS = 32


class TopicAuthorization(NamedTuple):
    granted: list[str]
    denied: list[str]
    approved: list[tuple[str, str | None]]
    errored: bool = False


def parse_topics(values: list[str]) -> list[tuple[str, str | None]]:
    parsed: dict[tuple[str, str | None], None] = {}
    for value in values:
        channel, separator, key = value.partition(":")
        if not _CHANNEL.fullmatch(channel) or (separator and not _KEY.fullmatch(key)):
            continue
        parsed[channel, key if separator else None] = None
        if len(parsed) == _MAX_TOPICS:
            break
    return list(parsed)


async def authorize_topics(
    request: Request,
    specs: Mapping[str, ChannelSpec],
    parsed: list[tuple[str, str | None]],
) -> TopicAuthorization:
    granted: list[str] = []
    denied: list[str] = []
    approved: list[tuple[str, str | None]] = []
    errored = False
    for channel, key in parsed:
        raw = channel if key is None else f"{channel}:{key}"
        spec = specs.get(channel)
        outcome = "deny" if spec is None else await _authorized(request, spec, key)
        if outcome == "allow":
            granted.append(raw)
            approved.append((channel, key))
        else:
            if outcome == "error":
                errored = True
            denied.append(raw)
    return TopicAuthorization(granted, denied, approved, errored)


async def _authorized(
    request: Request, spec: ChannelSpec, key: str | None
) -> Literal["allow", "deny", "error"]:
    if spec.permission is not None and not grants(
        await ensure_resolved_permissions(request), spec.permission
    ):
        return "deny"
    if spec.authorize is None:
        return "allow"
    try:
        return (
            "allow"
            if await spec.authorize(request, await resource_principal(request), key)
            else "deny"
        )
    except Exception:
        logger.exception("Realtime authorization failed for channel %s", spec.name)
        return "error"
