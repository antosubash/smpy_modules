"""A recorder of ``notify()`` calls; the rows are still written."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CapturedNotification:
    user_id: str
    kind: str
    title: str
    body: str | None
    link: str | None


@dataclass
class CapturedNotifications:
    items: list[CapturedNotification] = field(default_factory=list)

    def record(
        self, user_id: str, kind: str, title: str, body: str | None, link: str | None
    ) -> None:
        self.items.append(CapturedNotification(user_id, kind, title, body, link))

    def for_user(self, user_id: str) -> list[CapturedNotification]:
        return [c for c in self.items if c.user_id == user_id]
