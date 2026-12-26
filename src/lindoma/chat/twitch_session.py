"""Parse channel targets locally; never send a pasted URL to a network client."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

_HOSTS = frozenset({"twitch.tv", "www.twitch.tv", "m.twitch.tv"})
_RESERVED_PATHS = frozenset(
    {
        "activate",
        "creatorcamp",
        "directory",
        "downloads",
        "drops",
        "inventory",
        "jobs",
        "login",
        "moderator",
        "p",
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
_LOGIN = re.compile(r"[A-Za-z0-9_]{1,25}", re.ASCII)


class TwitchSessionError(RuntimeError):
    """Locally classified failure: message never includes a service response."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class TwitchChannelError(TwitchSessionError):
    def __init__(self):
        # URL/query can contain private text. This fixed message is safe for the UI.
        super().__init__("invalid_channel", "Invalid Twitch channel input.")


def normalize_twitch_channel(target: str) -> str:
    if not isinstance(target, str):
        raise TwitchChannelError
    value = target.strip()
    if not value or len(value) > 2048 or any(ord(ch) < 33 or ord(ch) == 127 for ch in value):
        raise TwitchChannelError
    name = value[1:] if value.startswith(("#", "@")) else value
    if _LOGIN.fullmatch(name):
        return name.lower()
    if value.split("/", 1)[0].lower() in _HOSTS:
        value = "https://" + value
    try:
        parts = urlsplit(value)
        if (
            parts.scheme not in {"https", "http"}
            or parts.netloc.lower() not in _HOSTS
            or "\\" in value
            or not parts.path.startswith("/")
        ):
            raise TwitchChannelError
    except ValueError:
        raise TwitchChannelError from None
    segments = parts.path.removeprefix("/").removesuffix("/").split("/")
    if len(segments) == 1 or (len(segments) == 2 and segments[1].lower() == "chat"):
        name = segments[0]
    elif len(segments) == 3 and segments[0].lower() == "popout" and segments[2].lower() == "chat":
        name = segments[1]
    else:
        raise TwitchChannelError
    if not _LOGIN.fullmatch(name) or name.lower() in _RESERVED_PATHS:
        raise TwitchChannelError
    return name.lower()
