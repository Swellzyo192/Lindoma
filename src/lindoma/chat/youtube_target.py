"""Find the video id in what the user typed."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

_ID = re.compile(r"[\w-]{11}", re.ASCII)
_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com"})
_ID_PATHS = frozenset({"live", "shorts", "embed", "v"})


def _linked_id(link: str) -> str:
    parts = urlsplit(link if "://" in link else f"https://{link}")
    if parts.scheme not in {"http", "https"}:
        return ""
    folder, _, name = parts.path.strip("/").partition("/")
    if parts.netloc.lower() == "youtu.be":
        return folder
    if parts.netloc.lower() not in _HOSTS:
        return ""
    if folder == "watch":
        return parse_qs(parts.query).get("v", [""])[0]
    return name if folder in _ID_PATHS else ""


def youtube_video_id(target: str) -> str:
    """Return the id from an id or a stream link; raise ``ValueError`` for the rest."""
    value = target.strip()
    try:
        video_id = value if _ID.fullmatch(value) else _linked_id(value)
    except ValueError:  # malformed host, for example an unclosed bracket
        video_id = ""
    if not _ID.fullmatch(video_id):
        message = "Укажите ссылку на YouTube-стрим или его ID."
        raise ValueError(message)
    return video_id
