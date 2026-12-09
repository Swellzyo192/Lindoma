"""Headless tests for lindoma.core.audio_devices (ШАГ A1).

Fake devices via an injected ``query`` callable and a tmp settings path — no
sounddevice backend, no network, no Qt. Covers: output filtering, default
marking, save/load round-trip, key preservation, and device resolution with
fallback when a saved device disappears.
"""

from __future__ import annotations

import json

import pytest

from lindoma.core import audio_devices
from lindoma.core.audio_devices import OutputDevice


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
        devices = audio_devices.list_output_devices(
            query=_fake_query(RAW_MIXED), default_output=0
        )
        names = [d.name for d in devices]
        assert names == ["Speakers", "CABLE Input"]
        assert all(d.max_output_channels > 0 for d in devices)

    def test_marks_default_device(self):
        devices = audio_devices.list_output_devices(
            query=_fake_query(RAW_MIXED), default_output=2
        )
        defaults = [d.name for d in devices if d.is_default]
        assert defaults == ["CABLE Input"]

    def test_no_default_when_index_absent(self):
        devices = audio_devices.list_output_devices(
            query=_fake_query(RAW_MIXED), default_output=99
        )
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