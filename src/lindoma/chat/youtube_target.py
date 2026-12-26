"""Validate a YouTube chat target locally; never forward a pasted arbitrary URL."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

_ID = re.compile(r"[A-Za-z0-9_-]{11}", re.ASCII)
_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com"})
_ID_PATHS = frozenset({"live", "shorts", "embed", "v"})


def youtube_video_id(target: object) -> str:
    """Accept an exact video ID or an official YouTube link."""
    value = target.strip() if isinstance(target, str) else ""
    if not value or len(value) > 2048 or any(ord(ch) < 33 or ord(ch) == 127 for ch in value) or "\\" in value:
        raise ValueError("Укажите ссылку на YouTube-стрим или его ID.")
    if _ID.fullmatch(value):
        return value
    try:
        parts = urlsplit(value if "://" in value else f"https://{value}")
        folder, _, name = parts.path.strip("/").partition("/")
        if parts.scheme not in {"http", "https"}:
            video_id = ""
        elif parts.netloc.lower() == "youtu.be" and not name:
            video_id = folder
        elif parts.netloc.lower() in _HOSTS and folder == "watch" and not name:
            values = parse_qs(parts.query, keep_blank_values=True).get("v", [])
            video_id = values[0] if len(values) == 1 else ""
        elif parts.netloc.lower() in _HOSTS and folder in _ID_PATHS:
            video_id = name
        else:
            video_id = ""
    except ValueError:
        video_id = ""
    if not _ID.fullmatch(video_id):
        raise ValueError("Укажите ссылку на YouTube-стрим или его ID.")
    return video_id
