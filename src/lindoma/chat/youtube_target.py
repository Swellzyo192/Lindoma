"""Normalize user-entered stream links without visiting the pasted URL."""

import re
from urllib.parse import parse_qs, urlsplit

_ID = re.compile(r"[A-Za-z0-9_-]{11}", re.ASCII)


def youtube_video_id(value: str) -> str:
    value = value.strip()
    if _ID.fullmatch(value):
        return value
    if len(value) > 2048 or any(ord(c) < 33 for c in value):
        raise ValueError("invalid_youtube_target")
    parts = urlsplit(value if "://" in value else "https://" + value)
    host = parts.netloc.lower()
    path = parts.path.strip("/").split("/")
    candidate = ""
    if parts.scheme in {"http", "https"}:
        if host == "youtu.be" and len(path) == 1:
            candidate = path[0]
        elif host in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
            if path == ["watch"]:
                ids = parse_qs(parts.query, keep_blank_values=True).get("v", [])
                candidate = ids[0] if len(ids) == 1 else ""
            elif len(path) == 2 and path[0] in {"live", "shorts", "embed"}:
                candidate = path[1]
    if not _ID.fullmatch(candidate):
        raise ValueError("invalid_youtube_target")
    return candidate
