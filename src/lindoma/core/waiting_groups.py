"""Bounded duplicate candidates. PendingMessages owns the lock and the queue IDs."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lindoma.chat.listeners import ChatMessage

MAX_VIEWER_LENGTH = 128
MAX_BADGES = 32
MAX_BADGE_LENGTH = 64
MAX_GROUP = 128
MAX_GROUPS = 500


@dataclass(frozen=True)
class GroupIdentity:
    original: str
    speech: str
    roles: tuple[bool, bool, bool, bool, tuple[str, ...]]


@dataclass(frozen=True)
class Arrival:
    key: GroupIdentity
    viewer: bytes
    wall: float
    revision: int


def arrival(msg: ChatMessage, speech: str, wall: float, revision: int) -> Arrival | None:
    if not 0 < len(msg.user) <= MAX_VIEWER_LENGTH or len(msg.badges) > MAX_BADGES:
        return None
    if any(len(badge) > MAX_BADGE_LENGTH for badge in msg.badges):
        return None
    roles = (
        msg.is_mod,
        msg.is_vip,
        msg.is_subscriber,
        msg.is_founder,
        tuple(sorted(set(msg.badges))),
    )
    viewer = hashlib.sha256(msg.user.casefold().encode("utf-8", errors="surrogatepass")).digest()
    return Arrival(GroupIdentity(msg.message, speech, roles), viewer, wall, revision)


@dataclass
class Candidate:
    message_id: str
    wall: float
    queue_time: float
    viewers: set[bytes]

    def accepts(self, new: Arrival, window: int, now: float, ttl: float) -> bool:
        return (
            0 <= new.wall - self.wall <= window
            and (ttl == 0 or now - self.queue_time <= ttl)
            and len(self.viewers) < MAX_GROUP
            and new.viewer not in self.viewers
        )
