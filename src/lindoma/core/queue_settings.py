"""How the session paces the messages, kept under ``queue`` in ``settings.json``."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any, cast

from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import current

MAX_PAUSE_S = 10.0
MAX_QUEUE_SIZE = 500
MIN_GROUP_WINDOW = 2
MAX_GROUP_WINDOW = 5
_KEY = "queue"


@dataclass(frozen=True)
class QueueSettings:
    pause_s: float = 0.0
    prepare_ahead: bool = True
    size: int = 100
    group_duplicates: bool = False
    group_window_s: int = 3


def load_queue_settings() -> QueueSettings:
    """Read the saved settings; malformed fields fall back to their defaults."""
    raw = read_settings(current().settings_file).get(_KEY)
    result = QueueSettings()
    if not isinstance(raw, dict):
        return result
    saved = cast("dict[str, object]", raw)
    pause_s = saved.get("pause_s")
    prepare_ahead = saved.get("prepare_ahead")
    size = saved.get("size")
    if (
        isinstance(pause_s, (int, float))
        and not isinstance(pause_s, bool)
        and 0 <= pause_s <= MAX_PAUSE_S
    ):
        result = replace(result, pause_s=float(pause_s))
    if isinstance(prepare_ahead, bool):
        result = replace(result, prepare_ahead=prepare_ahead)
    if type(size) is int and 1 <= size <= MAX_QUEUE_SIZE:
        result = replace(result, size=size)
    if isinstance(saved.get("group_duplicates"), bool):
        result = replace(result, group_duplicates=saved["group_duplicates"] is True)
    window = saved.get("group_window_s")
    if type(window) is int and MIN_GROUP_WINDOW <= window <= MAX_GROUP_WINDOW:
        result = replace(result, group_window_s=window)
    return result


def save_queue_settings(settings: QueueSettings) -> None:
    def apply(data: dict[str, Any]) -> None:
        data[_KEY] = asdict(settings)

    update_settings(current().settings_file, apply)
