"""Bounded candidates for grouping exact, approved waiting speech."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TypeAlias, cast

from lindoma.chat.listeners import ChatMessage

RoleKey: TypeAlias = tuple[bool, bool, bool, bool, tuple[str, ...]]
MAX_CANDIDATES = 500
MAX_MEMBERS = 128


def role_key(message: ChatMessage) -> RoleKey | None:
    badges: object = getattr(message, "badges", ())
    if not isinstance(badges, (list, tuple)):
        return None
    items = cast(list[object] | tuple[object, ...], badges)
    if len(items) > 32:
        return None
    valid: list[str] = []
    for badge in items:
        if not isinstance(badge, str) or len(badge) > 64:
            return None
        valid.append(badge)
    return (bool(getattr(message, "is_subscriber", False)), bool(getattr(message, "is_vip", False)),
            bool(getattr(message, "is_mod", False)), bool(getattr(message, "is_founder", False)),
            tuple(sorted(set(valid))))


def viewer_key(user: str) -> bytes | None:
    if not user or len(user) > 128:
        return None
    return hashlib.sha256(user.casefold().encode("utf-8", errors="surrogatepass")).digest()


@dataclass(frozen=True)
class GroupKey:
    original: str
    speech: str
    roles: RoleKey
    voice: str
    model_revision: int
    speed_revision: int
    window_s: int
    generation: int
    focus_revision: int = 0


@dataclass
class Candidate:
    message_id: str
    arrived: float
    viewers: set[bytes]

    def accepts(self, viewer: bytes, arrived: float, seconds: int) -> bool:
        return 0 <= arrived - self.arrived <= seconds and len(self.viewers) < MAX_MEMBERS and viewer not in self.viewers


class Chorus:
    """Caller serializes access under the controller's pending lock."""

    def __init__(self) -> None:
        self.candidates: dict[GroupKey, Candidate] = {}

    def clear(self) -> None:
        self.candidates.clear()

    def lookup(self, key: GroupKey, arrived: float, seconds: int) -> Candidate | None:
        while self.candidates:
            first = next(iter(self.candidates))
            if arrived - self.candidates[first].arrived <= seconds:
                break
            self.candidates.pop(first)
        return self.candidates.get(key)

    def add(self, key: GroupKey, message_id: str, viewer: bytes, arrived: float) -> None:
        self.candidates.pop(key, None)
        if len(self.candidates) >= MAX_CANDIDATES:
            self.candidates.pop(next(iter(self.candidates)))
        self.candidates[key] = Candidate(message_id, arrived, {viewer})
