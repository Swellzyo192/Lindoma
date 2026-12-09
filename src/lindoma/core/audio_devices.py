"""Output-device enumeration + persisted selection for stream audio routing.

Step A1: let a streamer point Lindoma's TTS at a specific output device
(e.g. a VB-Cable input or separate headphones) so OBS can capture the voice
separately from the game. The selection is stored in
``~/.config/lindoma/settings.json`` and re-applied at startup.

Everything here is headless and injectable: :func:`list_output_devices` takes
a ``query`` callable (defaults to ``sounddevice.query_devices``) and a
``default_output`` index, so unit tests drive it with fake devices.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

#: First entry of the device dropdown — play on whatever the OS uses.
DEFAULT_DEVICE_LABEL = "System default"

#: Persisted settings file (merged; other keys are preserved).
SETTINGS_PATH = Path.home() / ".config" / "lindoma" / "settings.json"


@dataclass(frozen=True)
class OutputDevice:
    """One output-capable audio device."""

    index: int
    name: str
    is_default: bool = False
    max_output_channels: int = 0


def _import_sounddevice():
    """Import sounddevice, returning ``None`` if the backend is unusable.

    On headless hosts (e.g. CI without a PulseAudio server) merely importing
    sounddevice runs ``_initialize()`` -> ``Pa_Initialize()`` and raises
    ``PortAudioError``. Callers that supply their own ``query``/``default_output``
    never need the module, so a failed import must not be fatal.
    """
    try:
        import sounddevice as sd
    except Exception:  # ImportError, or PortAudioError on backend-less hosts
        return None
    return sd


def list_output_devices(query=None, default_output=None) -> list[OutputDevice]:
    """Return output-capable devices; ``is_default`` marks the OS default.

    ``query`` defaults to ``sounddevice.query_devices`` and may be replaced
    with a fake returning the same list-of-dicts shape. If sounddevice is
    missing/unusable or the query raises, an empty list is returned — callers
    then treat the selection as unverifiable and fall back to the default.

    The sounddevice backend is only touched to fill in the *defaults* for
    ``query`` / ``default_output``; when both are supplied the module is never
    imported, so headless test runs stay backend-free.
    """
    if query is None or default_output is None:
        sd = _import_sounddevice()
        if sd is not None:
            if query is None:
                query = sd.query_devices
            if default_output is None:
                try:
                    default_output = sd.default.device[1]
                except Exception:  # pragma: no cover — no default output configured
                    default_output = None
        elif query is None:
            return []  # no backend and nothing injected -> nothing to enumerate

    if query is None:
        return []

    try:
        raw = list(query())
    except Exception:
        return []

    devices: list[OutputDevice] = []
    for pos, entry in enumerate(raw):
        if not isinstance(entry, dict):
            continue
        try:
            max_out = int(entry.get("max_output_channels", 0) or 0)
        except (TypeError, ValueError):
            max_out = 0
        if max_out <= 0:
            continue  # input-only device
        try:
            index = int(entry.get("index", pos))
        except (TypeError, ValueError):
            index = pos
        name = str(entry.get("name", "") or f"Device {index}")
        devices.append(
            OutputDevice(
                index=index,
                name=name,
                is_default=(default_output is not None and index == default_output),
                max_output_channels=max_out,
            )
        )
    return devices


def _read_settings(path: Path | None = None) -> dict:
    target = path or SETTINGS_PATH
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_settings(data: dict, path: Path | None = None) -> None:
    target = path or SETTINGS_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def load_output_device(path: Path | None = None) -> str:
    """Return the persisted output-device name, or "" for system default."""
    value = _read_settings(path).get("output_device", "")
    return str(value) if value else ""


def save_output_device(name: str, path: Path | None = None) -> None:
    """Persist the output-device name ("" clears it -> system default)."""
    data = _read_settings(path)
    data["output_device"] = name or ""
    _write_settings(data, path)


def resolve_device(saved: str, available: list[str]) -> tuple[str | None, bool]:
    """Map a saved device name to a playback target.

    Returns ``(device, found)`` where ``device`` is the name to play on (or
    ``None`` for the system default) and ``found`` is False only when a
    non-empty ``saved`` name is no longer among ``available`` — the caller
    then falls back to the default and warns.
    """
    saved = (saved or "").strip()
    if not saved:
        return None, True
    if saved in available:
        return saved, True
    return None, False


def resolve_device_index(name: str, devices: list[OutputDevice]) -> int | None:
    """Return the concrete device index for ``name`` (first match), else None.

    The same physical device can appear under several host APIs (MME,
    DirectSound, WASAPI, WDM-KS), so a bare name is ambiguous for
    :func:`sounddevice.play` — it raises "Multiple output devices found".
    Resolving the name to a single index makes playback deterministic.
    Returns ``None`` when no enumerated device matches the name.
    """
    name = (name or "").strip()
    if not name:
        return None
    for device in devices:
        if device.name == name:
            return device.index
    return None


def resolve_playback_device() -> str | int | None:
    """Convenience for preview paths: saved device if present, else None.

    Returns the device name when it cannot be mapped to an index (e.g. the
    device list is unavailable), otherwise the concrete device index.
    """
    saved = load_output_device()
    if not saved:
        return None
    devices = list_output_devices()
    names = [d.name for d in devices]
    device, _found = resolve_device(saved, names)
    if device is None:
        return None
    index = resolve_device_index(device, devices)
    return index if index is not None else device