"""Twitch channel input and the failures that end a chat session."""

from __future__ import annotations

import re
from enum import StrEnum
from urllib.parse import urlsplit


class SessionFailure(StrEnum):
    """Stable codes for logs and for translated texts."""

    INVALID_CHANNEL = "invalid_channel"
    CHANNEL_NOT_FOUND = "channel_not_found"
    NOT_CONFIGURED = "not_configured"
    STORAGE = "storage"
    AUTH = "auth"
    FORBIDDEN = "forbidden"
    REVOKED = "revoked"
    CONFLICT = "conflict"
    API = "api"


_LOGIN = re.compile(r"\w{1,25}", re.ASCII)
_HOSTS = frozenset({"twitch.tv", "www.twitch.tv", "m.twitch.tv"})
_SITE_PAGES = frozenset(
    {
        "activate",
        "directory",
        "downloads",
        "drops",
        "inventory",
        "jobs",
        "login",
        "moderator",
        "popout",
        "products",
        "search",
        "settings",
        "signup",
        "store",
        "subscriptions",
        "team",
        "turbo",
        "videos",
        "wallet",
    }
)


class TwitchSessionError(RuntimeError):
    """Failure that a retry cannot fix; the text never quotes a service response."""

    def __init__(self, code: SessionFailure, message: str) -> None:
        super().__init__(message)
        self.code = code


def _linked_channel(link: str) -> str:
    parts = urlsplit(link if "://" in link else f"https://{link}")
    if parts.scheme not in {"http", "https"} or parts.netloc.lower() not in _HOSTS:
        return ""
    match parts.path.strip("/").lower().split("/"):
        case [login] | [login, "chat"] | ["popout", login, "chat"]:
            return "" if login in _SITE_PAGES else login
        case _:
            return ""


def normalize_twitch_channel(target: str) -> str:
    """Return the login from a name, ``#name``, ``@name`` or a channel link."""
    value = target.strip()
    name = value.removeprefix("#").removeprefix("@").lower()
    try:
        login = name if _LOGIN.fullmatch(name) else _linked_channel(value)
    except ValueError:  # malformed host, for example an unclosed bracket
        login = ""
    if not _LOGIN.fullmatch(login):
        raise TwitchSessionError(
            SessionFailure.INVALID_CHANNEL, "Укажите имя канала Twitch или ссылку на него."
        )
    return login
