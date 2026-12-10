"""Per-voice volume/speed tuning persisted in ``settings.json``.

Advanced-mode slice 1: every voice can carry its own playback volume and
synthesis speed. The values live under the ``voice_settings`` key of
``~/.config/lindoma/settings.json`` — the same merged file that stores the
output-device selection — so other keys survive every write. Everything is
headless and injectable: each function accepts an optional ``path`` and
unit tests point it at a temp file (or patch ``SETTINGS_PATH``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lindoma.core.audio_devices import SETTINGS_PATH

#: Allowed range for the per-voice volume multiplier.
MIN_VOLUME = 0.0
MAX_VOLUME = 1.0
#: Allowed range for the per-voice speech-rate multiplier.
MIN_SPEED = 0.5
MAX_SPEED = 2.0
#: Defaults used when a voice has no saved tuning.
DEFAULT_VOLUME = 1.0
DEFAULT_SPEED = 1.0

_KEY = "voice_settings"


@dataclass
class VoiceTuning:
    """One voice's persisted playback tuning."""

    volume: float = DEFAULT_VOLUME
    speed: float = DEFAULT_SPEED


def _clamp(value: Any, low: float, high: float, default: float) -> float:
    """Coerce ``value`` into ``[low, high]``, falling back to ``default``."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if num != num:  # NaN
        return default
    return max(low, min(high, num))


def _read_settings(path: Path | None = None) -> dict:
    """Return the merged settings dict (``{}`` when missing/corrupt)."""
    target = path or SETTINGS_PATH
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_settings(data: dict, path: Path | None = None) -> None:
    """Atomically-ish write the merged settings dict back to disk."""
    target = path or SETTINGS_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def load_voice_settings(path: Path | None = None) -> dict[str, VoiceTuning]:
    """Return every saved per-voice tuning (empty dict when none saved)."""
    raw = _read_settings(path).get(_KEY)
    if not isinstance(raw, dict):
        return {}
    result: dict[str, VoiceTuning] = {}
    for voice_id, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        result[str(voice_id)] = VoiceTuning(
            volume=_clamp(entry.get("volume"), MIN_VOLUME, MAX_VOLUME, DEFAULT_VOLUME),
            speed=_clamp(entry.get("speed"), MIN_SPEED, MAX_SPEED, DEFAULT_SPEED),
        )
    return result


def get_voice_tuning(voice_id: str, path: Path | None = None) -> VoiceTuning:
    """Return the tuning saved for ``voice_id`` (defaults when unsaved)."""
    return load_voice_settings(path).get(voice_id or "", VoiceTuning())


def save_voice_tuning(
    voice_id: str,
    volume: float,
    speed: float,
    path: Path | None = None,
) -> VoiceTuning:
    """Persist ``voice_id``'s volume/speed and return the clamped tuning.

    The ``voice_settings`` key is merged into the existing settings file, so
    the output-device selection and any other keys survive the write.
    """
    voice_id = (voice_id or "").strip()
    if not voice_id:
        raise ValueError("voice_id must be a non-empty string")
    tuning = VoiceTuning(
        volume=_clamp(volume, MIN_VOLUME, MAX_VOLUME, DEFAULT_VOLUME),
        speed=_clamp(speed, MIN_SPEED, MAX_SPEED, DEFAULT_SPEED),
    )
    data = _read_settings(path)
    raw = data.get(_KEY)
    entries: dict[str, Any] = dict(raw) if isinstance(raw, dict) else {}
    entries[voice_id] = {"volume": tuning.volume, "speed": tuning.speed}
    data[_KEY] = entries
    _write_settings(data, path)
    return tuning
