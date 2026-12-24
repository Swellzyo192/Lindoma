"""Headless tests for lindoma.core.audio_devices (step A1).

Fake devices via an injected ``query`` callable and a tmp settings path - no
sounddevice backend, no network, no Qt. Covers: output filtering, default
marking, save/load round-trip, key preservation, and device resolution with
fallback when a saved device disappears.
"""

from __future__ import annotations

import json
import sys

import pytest

from lindoma.core import audio_devices
from lindoma.core.audio_devices import OutputDevice
from lindoma.core.runtime import play_wav


# --- Fake query devices ------------------------------------------------------


def _fake_query(devices):
    """Return a query callable that yields the given raw device dicts."""
    return lambda: devices


RAW_MIXED = [
    {"index": 0, "name": "Speakers", "max_output_channels": 2},
    {"index": 1, "name": "Microphone", "max_output_channels": 0},  # input-only
    {"index": 2, "name": "CABLE Input", "max_output_channels": 2},
    {"index": 3, "name": "Headset (no out)", "max_output_channels": 0},
]


# --- list_output_devices -----------------------------------------------------


class TestListOutputDevices:
    def test_filters_input_only_devices(self):
        devices = audio_devices.list_output_devices(query=_fake_query(RAW_MIXED), default_output=0)
        names = [d.name for d in devices]
        assert names == ["Speakers", "CABLE Input"]
        assert all(d.max_output_channels > 0 for d in devices)

    def test_marks_default_device(self):
        devices = audio_devices.list_output_devices(query=_fake_query(RAW_MIXED), default_output=2)
        defaults = [d.name for d in devices if d.is_default]
        assert defaults == ["CABLE Input"]

    def test_no_default_when_index_absent(self):
        devices = audio_devices.list_output_devices(query=_fake_query(RAW_MIXED), default_output=99)
        assert all(not d.is_default for d in devices)

    def test_empty_on_query_error(self):
        def boom():
            raise RuntimeError("no audio backend")

        assert audio_devices.list_output_devices(query=boom, default_output=0) == []

    def test_empty_on_empty_query(self):
        assert audio_devices.list_output_devices(query=_fake_query([]), default_output=0) == []

    def test_non_dict_entries_skipped(self):
        devices = audio_devices.list_output_devices(
            query=_fake_query([None, {"index": 0, "name": "Speakers", "max_output_channels": 2}]),
            default_output=0,
        )
        assert [d.name for d in devices] == ["Speakers"]


# --- save / load -------------------------------------------------------------


class TestSaveLoad:
    def test_roundtrip(self, tmp_path):
        path = tmp_path / "settings.json"
        audio_devices.save_output_device("CABLE Input", path=path)
        assert audio_devices.load_output_device(path=path) == "CABLE Input"

    def test_empty_clears_to_default(self, tmp_path):
        path = tmp_path / "settings.json"
        audio_devices.save_output_device("CABLE Input", path=path)
        audio_devices.save_output_device("", path=path)
        assert audio_devices.load_output_device(path=path) == ""

    def test_missing_file_returns_empty(self, tmp_path):
        path = tmp_path / "nope" / "settings.json"
        assert audio_devices.load_output_device(path=path) == ""

    def test_corrupt_file_returns_empty(self, tmp_path):
        path = tmp_path / "settings.json"
        path.write_text("{not json", encoding="utf-8")
        assert audio_devices.load_output_device(path=path) == ""

    def test_preserves_other_keys(self, tmp_path):
        path = tmp_path / "settings.json"
        path.write_text(json.dumps({"theme": "dark", "volume": 0.8}), encoding="utf-8")
        audio_devices.save_output_device("CABLE Input", path=path)
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["theme"] == "dark"
        assert data["volume"] == 0.8
        assert data["output_device"] == "CABLE Input"


# --- resolve_device ----------------------------------------------------------


class TestResolveDevice:
    def test_found_returns_name(self):
        device, found = audio_devices.resolve_device("CABLE Input", ["Speakers", "CABLE Input"])
        assert device == "CABLE Input"
        assert found is True

    def test_missing_returns_none_not_found(self):
        device, found = audio_devices.resolve_device("Gone", ["Speakers"])
        assert device is None
        assert found is False

    def test_empty_saved_is_default_found(self):
        device, found = audio_devices.resolve_device("", ["Speakers"])
        assert device is None
        assert found is True

    def test_whitespace_saved_treated_as_empty(self):
        device, found = audio_devices.resolve_device("   ", ["Speakers"])
        assert device is None
        assert found is True


# --- resolve_device_index ----------------------------------------------------


class TestResolveDeviceIndex:
    def test_returns_first_matching_index(self):
        devices = [
            OutputDevice(index=4, name="Speakers", is_default=True),
            OutputDevice(index=7, name="CABLE Input"),
        ]
        assert audio_devices.resolve_device_index("CABLE Input", devices) == 7

    def test_first_match_wins_when_name_duplicated(self):
        # Same physical device under two host APIs -> first enumerated index.
        devices = [
            OutputDevice(index=22, name="M27Q"),
            OutputDevice(index=29, name="M27Q"),
        ]
        assert audio_devices.resolve_device_index("M27Q", devices) == 22

    def test_missing_name_returns_none(self):
        devices = [OutputDevice(index=0, name="Speakers", is_default=True)]
        assert audio_devices.resolve_device_index("Gone", devices) is None

    def test_empty_or_whitespace_returns_none(self):
        devices = [OutputDevice(index=0, name="Speakers", is_default=True)]
        assert audio_devices.resolve_device_index("", devices) is None
        assert audio_devices.resolve_device_index("   ", devices) is None


# --- resolve_playback_device -------------------------------------------------


class TestResolvePlaybackDevice:
    def test_returns_saved_when_present(self, monkeypatch):
        monkeypatch.setattr(audio_devices, "load_output_device", lambda path=None: "CABLE Input")
        monkeypatch.setattr(
            audio_devices,
            "list_output_devices",
            lambda *a, **k: [
                OutputDevice(index=0, name="Speakers", is_default=True),
                OutputDevice(index=1, name="CABLE Input"),
            ],
        )
        assert audio_devices.resolve_playback_device() == 1

    def test_returns_none_when_saved_missing(self, monkeypatch):
        monkeypatch.setattr(audio_devices, "load_output_device", lambda path=None: "Gone")
        monkeypatch.setattr(
            audio_devices,
            "list_output_devices",
            lambda *a, **k: [OutputDevice(index=0, name="Speakers", is_default=True)],
        )
        assert audio_devices.resolve_playback_device() is None

    def test_returns_none_when_nothing_saved(self, monkeypatch):
        monkeypatch.setattr(audio_devices, "load_output_device", lambda path=None: "")
        assert audio_devices.resolve_playback_device() is None


# --- Fake sounddevice for play_wav tests ------------------------------------


def _fake_sounddevice(monkeypatch, fail_devices=()):
    """Install a fake sounddevice whose OutputStream records the device used.

    ``fail_devices`` holds names/indexes that raise on enter, simulating an
    unavailable device. Returns the list that receives ``(device, data)`` for
    every successful write, so tests can assert which device was played on.
    """
    import types

    import numpy as np

    opened: list = []

    class _Stream:
        def __init__(self, samplerate, channels, device):
            self.samplerate = samplerate
            self.channels = channels
            self.device = device

        def __enter__(self):
            if self.device in fail_devices:
                raise RuntimeError(f"device unavailable: {self.device!r}")
            return self

        def __exit__(self, *exc):
            return False

        def write(self, data):
            opened.append((self.device, data))

    fake_sd = types.ModuleType("sounddevice")
    fake_sd.OutputStream = lambda samplerate, channels, device: _Stream(
        samplerate, channels, device
    )
    fake_sf = types.ModuleType("soundfile")
    fake_sf.read = lambda buf, dtype=None: (np.zeros(4, dtype="float32"), 22050)
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)
    return opened


# --- Step 10: the four spec-named audio-routing tests ------------------------


class TestStep10AudioRouting:
    """The four tests required by step 10 (TTS routing to OBS)."""

    def test_list_output_devices(self):
        # list_output_devices returns the output-capable devices from the query.
        devices = audio_devices.list_output_devices(query=_fake_query(RAW_MIXED), default_output=0)
        assert [d.name for d in devices] == ["Speakers", "CABLE Input"]
        assert all(d.max_output_channels > 0 for d in devices)

    def test_save_load_device_setting(self, tmp_path):
        # The selection round-trips through settings.json and survives a re-read.
        path = tmp_path / "settings.json"
        audio_devices.save_output_device("CABLE Input", path=path)
        assert audio_devices.load_output_device(path=path) == "CABLE Input"
        assert audio_devices.load_output_device(path=path) == "CABLE Input"

    def test_play_wav_with_device(self, monkeypatch):
        # play_wav plays on the requested device via sounddevice.OutputStream.
        opened = _fake_sounddevice(monkeypatch)
        play_wav(b"RIFF....WAVE", volume=0.5, device="CABLE Input")
        assert len(opened) == 1
        assert opened[0][0] == "CABLE Input"

    def test_fallback_to_default(self, monkeypatch):
        # When the device is unavailable, play_wav falls back to the default.
        opened = _fake_sounddevice(monkeypatch, fail_devices=("Gone",))
        play_wav(b"RIFF....WAVE", device="Gone")
        assert [device for device, _ in opened] == [None]


# ── Pseudo-device filter (Sound Mapper) ────────────────────────────────────


class TestPseudoDeviceFilter:
    def test_russian_sound_mapper_filtered_out(self):
        mapper = {
            "index": 4,
            "name": "Переназначение звуковых устр. - Output",
            "max_output_channels": 2,
        }
        devices = audio_devices.list_output_devices(
            query=_fake_query(
                [
                    mapper,
                    {"index": 5, "name": "SteelSeries Sonar - Gaming", "max_output_channels": 8},
                ]
            ),
            default_output=5,
        )
        names = [d.name for d in devices]
        assert "Переназначение звуковых устр. - Output" not in names
        assert "SteelSeries Sonar - Gaming" in names

    def test_english_sound_mapper_filtered_out(self):
        devices = audio_devices.list_output_devices(
            query=_fake_query(
                [
                    {"index": 0, "name": "Sound Mapper", "max_output_channels": 2},
                    {"index": 1, "name": "Speakers", "max_output_channels": 2},
                ]
            ),
            default_output=1,
        )
        assert [d.name for d in devices] == ["Speakers"]


# ── Dedup by physical name, WASAPI preferred ───────────────────────────────


class TestDedupByPhysicalName:
    HOSTAPIS = {0: "MME", 1: "Windows DirectSound", 2: "Windows WASAPI"}

    def test_same_name_under_two_hostapis_collapses_to_wasapi(self):
        devices = audio_devices.list_output_devices(
            query=_fake_query(
                [
                    {"index": 17, "name": "M27Q", "max_output_channels": 2, "hostapi": 1},
                    {"index": 25, "name": "M27Q", "max_output_channels": 2, "hostapi": 2},
                ]
            ),
            default_output=99,
            hostapi_names=self.HOSTAPIS,
        )
        assert len(devices) == 1
        assert devices[0].index == 25
        assert devices[0].hostapi == "Windows WASAPI"

    def test_dedup_preserves_default_flag_across_hostapis(self):
        devices = audio_devices.list_output_devices(
            query=_fake_query(
                [
                    {"index": 5, "name": "Sonar", "max_output_channels": 8, "hostapi": 0},
                    {"index": 30, "name": "Sonar", "max_output_channels": 8, "hostapi": 2},
                ]
            ),
            default_output=5,
            hostapi_names=self.HOSTAPIS,
        )
        assert len(devices) == 1
        assert devices[0].hostapi == "Windows WASAPI"
        assert devices[0].is_default is True

    def test_hostapi_resolved_from_injected_table(self):
        devices = audio_devices.list_output_devices(
            query=_fake_query(
                [
                    {"index": 7, "name": "M27Q", "max_output_channels": 2, "hostapi": 0},
                ]
            ),
            default_output=99,
            hostapi_names=self.HOSTAPIS,
        )
        assert devices[0].hostapi == "MME"

    def test_hostapi_empty_without_table(self):
        devices = audio_devices.list_output_devices(
            query=_fake_query(
                [
                    {"index": 7, "name": "M27Q", "max_output_channels": 2, "hostapi": 0},
                ]
            ),
            default_output=99,
        )
        assert devices[0].hostapi == ""


# ── resolve_device_index prefers the WASAPI endpoint ───────────────────────


class TestResolveWasapiPreference:
    def test_resolve_prefers_wasapi_over_directsound(self):
        devices = [
            audio_devices.OutputDevice(index=19, name="M27Q", hostapi="Windows DirectSound"),
            audio_devices.OutputDevice(index=25, name="M27Q", hostapi="Windows WASAPI"),
        ]
        assert audio_devices.resolve_device_index("M27Q", devices) == 25

    def test_resolve_prefers_wasapi_over_mme(self):
        devices = [
            audio_devices.OutputDevice(index=7, name="M27Q", hostapi="MME"),
            audio_devices.OutputDevice(index=25, name="M27Q", hostapi="Windows WASAPI"),
        ]
        assert audio_devices.resolve_device_index("M27Q", devices) == 25

    def test_resolve_single_match_returns_its_index(self):
        devices = [
            audio_devices.OutputDevice(index=25, name="M27Q", hostapi="Windows WASAPI"),
            audio_devices.OutputDevice(index=26, name="Realtek", hostapi="Windows WASAPI"),
        ]
        assert audio_devices.resolve_device_index("M27Q", devices) == 25
