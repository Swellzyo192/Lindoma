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

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, SupportsIndex, SupportsInt, cast

from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import UserDataPaths

#: First entry of the device dropdown — play on whatever the OS uses.
DEFAULT_DEVICE_LABEL = "System default"

#: Persisted settings file (merged; other keys are preserved).
# Profile-mode default via the user-data paths object; portable mode overrides
# it by re-pointing this module constant (see lindoma.cli).
SETTINGS_PATH = UserDataPaths().settings_file


@dataclass(frozen=True)
class OutputDevice:
    """One output-capable audio device.

    ``hostapi`` is the human-readable host-API name (``Windows WASAPI``,
    ``MME``, ``Windows DirectSound``, ``Windows WDM-KS``). It is empty when the
    enumeration could not resolve it (e.g. an injected fake query without a
    host-API table). The same physical device is enumerated once per host API
    under a different ``index``; WASAPI is the preferred endpoint (see
    :func:`_hostapi_rank`).
    """

    index: int
    name: str
    is_default: bool = False
    max_output_channels: int = 0
    hostapi: str = ""


class _AudioDefaults(Protocol):
    @property
    def device(self) -> Sequence[int | str | None]: ...


class _HostApi(Protocol):
    def __getitem__(self, key: Literal["name"]) -> str: ...


class _SoundDevice(Protocol):
    @property
    def default(self) -> _AudioDefaults: ...

    def query_devices(self) -> Iterable[object]: ...

    def query_hostapis(self) -> Iterable[_HostApi]: ...


def _import_sounddevice() -> _SoundDevice | None:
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
    # sounddevice is imported lazily and supplies this untyped PortAudio API.
    return cast(_SoundDevice, sd)


#: Name fragments that mark a Windows pseudo-device rather than real hardware.
#: The localized Sound Mapper shows up as <<Sound device remapping -
#: Output» (full or abbreviated); the English build uses "Sound Mapper".
#: These mirror the whole OS but are not physical endpoints, so they are
#: hidden from the device dropdown.
_PSEUDO_DEVICE_PATTERNS = (
    "sound mapper",
    "переназначение звуковых устр",
    "sound remap",
)


def _is_pseudo_device(name: str) -> bool:
    """True for Sound Mapper / remap pseudo-devices that are not real hardware."""
    lowered = (name or "").lower()
    return any(pattern in lowered for pattern in _PSEUDO_DEVICE_PATTERNS)


def _hostapi_rank(hostapi: str) -> int:
    """Rank a host-API name so the preferred endpoint wins dedup/resolve.

    WASAPI is the modern Windows audio endpoint and is preferred; WDM-KS and
    DirectSound follow; legacy MME last. Unknown/other APIs (ALSA, PulseAudio)
    rank below every known Windows API so they never override a real endpoint.
    """
    lowered = (hostapi or "").lower()
    if "wasapi" in lowered:
        return 3
    if "wdm-ks" in lowered or "wdmks" in lowered:
        return 2
    if "directsound" in lowered:
        return 1
    if "mme" in lowered:
        return 0
    return -1


def _dedup_by_name(devices: list[OutputDevice]) -> list[OutputDevice]:
    """Collapse one physical device enumerated under several host APIs.

    The same device appears once per host API (MME, DirectSound, WASAPI,
    WDM-KS) under a different index. Keep a single entry per physical name,
    preferring the WASAPI endpoint, and preserve the order of first
    appearance. The ``is_default`` flag is carried over: if any host-API
    entry of the device matched the OS default index, the kept entry stays
    marked default.
    """
    best: dict[str, OutputDevice] = {}
    was_default: dict[str, bool] = {}
    order: list[str] = []
    for device in devices:
        if device.name not in best:
            order.append(device.name)
            best[device.name] = device
            was_default[device.name] = device.is_default
        else:
            was_default[device.name] = was_default[device.name] or device.is_default
            if _hostapi_rank(device.hostapi) > _hostapi_rank(best[device.name].hostapi):
                best[device.name] = device
    result: list[OutputDevice] = []
    for name in order:
        device = best[name]
        if was_default[name] and not device.is_default:
            device = OutputDevice(
                index=device.index,
                name=device.name,
                is_default=True,
                max_output_channels=device.max_output_channels,
                hostapi=device.hostapi,
            )
        result.append(device)
    return result


def list_output_devices(
    query: Callable[[], Iterable[object]] | None = None,
    default_output: int | str | None = None,
    hostapi_names: dict[int, str] | None = None,
) -> list[OutputDevice]:
    """Return output-capable devices; ``is_default`` marks the OS default.

    ``query`` defaults to ``sounddevice.query_devices`` and may be replaced
    with a fake returning the same list-of-dicts shape. If sounddevice is
    missing/unusable or the query raises, an empty list is returned - callers
    then treat the selection as unverifiable and fall back to the default.

    The sounddevice backend is only touched to fill in the *defaults* for
    ``query`` / ``default_output`` and to resolve the host-API table; when
    both ``query`` and ``default_output`` are supplied the module is never
    imported, so headless test runs stay backend-free. ``hostapi_names`` maps
    a host-API index to its name and can be injected the same way; otherwise
    it is read from ``sounddevice.query_hostapis()``.

    Pseudo-devices (the Windows Sound Mapper / the localized
    ``Sound device remapping`` entry) are dropped, and one physical device
    enumerated under several host APIs is collapsed to a single entry
    preferring the WASAPI endpoint (see :func:`_dedup_by_name`).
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
            if hostapi_names is None:
                try:
                    hostapi_names = {i: h["name"] for i, h in enumerate(sd.query_hostapis())}
                except Exception:  # pragma: no cover — host-API table unavailable
                    hostapi_names = {}
        elif query is None:
            return []  # no backend and nothing injected -> nothing to enumerate

    if hostapi_names is None:
        hostapi_names = {}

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
        fields = cast(Mapping[str, object], entry)
        try:
            # int() validates the backend value; rejected input uses the
            # existing conservative fallback rather than trusting a type hint.
            max_out = int(cast(str | bytes | bytearray | SupportsInt | SupportsIndex,
                               fields.get("max_output_channels", 0) or 0))
        except (TypeError, ValueError):
            max_out = 0
        if max_out <= 0:
            continue  # input-only device
        try:
            index = int(cast(str | bytes | bytearray | SupportsInt | SupportsIndex, fields.get("index", pos)))
        except (TypeError, ValueError):
            index = pos
        name = str(fields.get("name", "") or f"Device {index}")
        if _is_pseudo_device(name):
            continue  # Sound Mapper / remap pseudo-device, not real hardware
        hostapi_index = fields.get("hostapi")
        hostapi = ""
        if isinstance(hostapi_index, int):
            hostapi = hostapi_names.get(hostapi_index, "")
        devices.append(
            OutputDevice(
                index=index,
                name=name,
                is_default=(default_output is not None and index == default_output),
                max_output_channels=max_out,
                hostapi=hostapi,
            )
        )
    return _dedup_by_name(devices)


def load_output_device(path: Path | None = None) -> str:
    """Return the persisted output-device name, or "" for system default."""
    value = read_settings(path or SETTINGS_PATH).get("output_device", "")
    return str(value) if value else ""


def save_output_device(name: str, path: Path | None = None) -> None:
    """Persist the output-device name ("" clears it -> system default)."""
    update_settings(path or SETTINGS_PATH, lambda data: data.update(output_device=name or ""))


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
    """Return the concrete device index for ``name``, else None.

    The same physical device can appear under several host APIs (MME,
    DirectSound, WASAPI, WDM-KS), so a bare name is ambiguous for
    :func:`sounddevice.play` — it raises "Multiple output devices found".
    Resolving the name to a single index makes playback deterministic.
    When more than one entry shares the name, the WASAPI endpoint is
    preferred (see :func:`_hostapi_rank`); with no host-API information the
    first match wins, preserving the historical behaviour. Returns ``None``
    when no enumerated device matches the name.
    """
    name = (name or "").strip()
    if not name:
        return None
    matches = [device for device in devices if device.name == name]
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0].index
    return max(matches, key=lambda device: _hostapi_rank(device.hostapi)).index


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