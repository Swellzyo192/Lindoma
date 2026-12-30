"""The two optional stream shortcuts. A missing setting never assigns a key."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, cast

from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import current

# Function keys avoid layout-dependent letters. F12 is reserved for the Windows debugger.
CHORDS = {
    f"{prefix}F{number}": (mods, 0x70 + number - 1)
    for prefix, mods in (("", 0), ("Ctrl+", 2), ("Ctrl+Shift+", 6), ("Alt+Shift+", 5))
    for number in range(1, 12)
}


@dataclass(frozen=True)
class StreamKeys:
    skip: str = ""
    pause: str = ""


def load_keys() -> StreamKeys:
    data = read_settings(current().settings_file).get("stream_hotkeys")
    if not isinstance(data, dict):
        return StreamKeys()
    fields = cast("dict[str, object]", data)
    skip, pause = fields.get("skip"), fields.get("pause")
    return StreamKeys(
        skip if isinstance(skip, str) else "", pause if isinstance(pause, str) else ""
    )


def save_keys(keys: StreamKeys) -> None:
    def apply(data: dict[str, Any]) -> None:
        data["stream_hotkeys"] = asdict(keys)

    update_settings(current().settings_file, apply)
