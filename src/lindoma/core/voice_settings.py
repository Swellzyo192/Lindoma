"""Per-voice volume/speed tuning persisted in ``settings.json``.

Advanced-mode slice 1: every voice can carry its own playback volume and
synthesis speed. The values live under the ``voice_settings`` key of
``~/.config/lindoma/settings.json`` — the same merged file that stores the
output-device selection — so other keys survive every write. Everything is
headless and injectable: each function accepts an optional ``path`` and
unit tests point it at a temp file (or patch ``SETTINGS_PATH``).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lindoma.core.audio_devices import SETTINGS_PATH
from lindoma.core.settings_store import (
    SettingsFormatError,
    read_settings,
    update_settings,
)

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


def load_voice_settings(path: Path | None = None) -> dict[str, VoiceTuning]:
    """Return every saved per-voice tuning (empty dict when none saved)."""
    raw = read_settings(path or SETTINGS_PATH).get(_KEY)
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

    def apply(data: dict[str, Any]) -> None:
        raw = data.get(_KEY)
        entries = dict(raw) if isinstance(raw, dict) else {}
        entries[voice_id] = {"volume": tuning.volume, "speed": tuning.speed}
        data[_KEY] = entries

    target = path or SETTINGS_PATH
    try:
        update_settings(target, apply)
    except SettingsFormatError:
        # A corrupt settings file reads as empty: reset it cleanly rather
        # than failing every future tune/save (merged slice-1 contract).
        reset_voice_settings(target)
    update_settings(target, apply)
    return tuning


def reset_voice_settings(path: Path | None = None) -> None:
    """Replace a damaged settings file with a fresh, valid document."""
    target = Path(path or SETTINGS_PATH)
    # update_settings would re-read (and re-raise on) the corrupt document,
    # so discard it first; the next write then starts from an empty profile.
    try:
        target.unlink(missing_ok=True)
    except OSError:
        pass
    update_settings(target, lambda data: data.clear())
