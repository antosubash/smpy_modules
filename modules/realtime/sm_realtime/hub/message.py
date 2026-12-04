"""Versioned invalidation messages exchanged between realtime processes."""

import json
from dataclasses import dataclass


@dataclass(frozen=True)
class RealtimeMessage:
    channel: str
    key: str | None
    event: str
    only: tuple[str, ...]
    tenant: str
    exclude: str | None
    origin: str
    id: str

    def to_wire(self) -> str:
        return json.dumps(
            {
                "v": 1,
                "id": self.id,
                "tenant": self.tenant,
                "channel": self.channel,
                "key": self.key,
                "event": self.event,
                "only": self.only,
                "exclude": self.exclude,
                "origin": self.origin,
            },
            separators=(",", ":"),
        )

    @classmethod
    def from_wire(cls, wire: str | bytes) -> "RealtimeMessage":
        data = json.loads(wire)
        if not isinstance(data, dict) or type(data.get("v")) is not int or data["v"] != 1:
            raise ValueError("Unsupported realtime wire version")
        required = ("id", "tenant", "channel", "event", "origin")
        nullable = ("key", "exclude")
        only = data.get("only")
        if (
            any(not isinstance(data.get(field), str) for field in required)
            or any(
                field not in data or (data[field] is not None and not isinstance(data[field], str))
                for field in nullable
            )
            or not isinstance(only, list)
            or any(not isinstance(prop, str) for prop in only)
        ):
            raise ValueError("Malformed realtime message")
        return cls(
            channel=data["channel"],
            key=data["key"],
            event=data["event"],
            only=tuple(only),
            tenant=data["tenant"],
            exclude=data["exclude"],
            origin=data["origin"],
            id=data["id"],
        )
