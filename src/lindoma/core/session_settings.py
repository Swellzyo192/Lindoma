"""Last-used chat session choices, kept under ``session`` in ``settings.json``.

Only what the user typed or picked is stored; credentials never go here.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import current

DEFAULT_MASTER_VOLUME = 80
_KEY = "session"
_PLATFORMS = ("twitch", "youtube")


@dataclass
class SessionSettings:
    platform: str = "twitch"
    channel: str = ""
    video_id: str = ""
    voice_id: str = ""
    master_volume: int = DEFAULT_MASTER_VOLUME


def load_session(path: Path | None = None) -> SessionSettings:
    """Read the saved session; malformed fields fall back to their defaults."""
    raw = read_settings(path or current().settings_file).get(_KEY)
    result = SessionSettings()
    if not isinstance(raw, dict):
        return result
    if raw.get("platform") in _PLATFORMS:
        result.platform = raw["platform"]
    for name in ("channel", "video_id", "voice_id"):
        if isinstance(raw.get(name), str):
            setattr(result, name, raw[name])
    volume = raw.get("master_volume")
    if type(volume) is int and 0 <= volume <= 100:
        result.master_volume = volume
    return result


def save_session(path: Path | None = None, **changes: Any) -> None:
    """Merge the given fields into the saved session; skip the write if unchanged."""
    unknown = changes.keys() - asdict(SessionSettings()).keys()
    if unknown:
        raise TypeError(f"Unknown session fields: {sorted(unknown)}")
    target = path or current().settings_file
    saved = read_settings(target).get(_KEY)
    if isinstance(saved, dict) and all(saved.get(k) == v for k, v in changes.items()):
        return

    def apply(data: dict[str, Any]) -> None:
        previous = data.get(_KEY)
        data[_KEY] = {**(previous if isinstance(previous, dict) else {}), **changes}

    update_settings(target, apply)
