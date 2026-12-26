"""Tests for lindoma/core/voice_settings.py — per-voice volume/speed persistence.

Advanced-mode slice 1: every voice carries its own playback volume and synthesis
speed, stored under the ``voice_settings`` key of settings.json. Each function
accepts an optional ``path``, so tests point it at a temp file and never touch
the real settings.
"""

import json

import pytest

from lindoma.core.voice_settings import (
    DEFAULT_SPEED,
    DEFAULT_VOLUME,
    MAX_SPEED,
    MAX_VOLUME,
    MIN_SPEED,
    MIN_VOLUME,
    VoiceTuning,
    get_voice_tuning,
    load_voice_settings,
    save_voice_tuning,
)


@pytest.fixture
def settings_file(tmp_path):
    """Path to an empty temp settings.json."""
    return tmp_path / "settings.json"


class TestSaveAndLoad:
    def test_save_returns_clamped_tuning(self, settings_file):
        tuning = save_voice_tuning("voice-a", 0.7, 1.3, settings_file)
        assert tuning.volume == pytest.approx(0.7)
        assert tuning.speed == pytest.approx(1.3)

    def test_get_reads_back_saved_tuning(self, settings_file):
        save_voice_tuning("voice-a", 0.4, 1.8, settings_file)
        loaded = get_voice_tuning("voice-a", settings_file)
        assert loaded.volume == pytest.approx(0.4)
        assert loaded.speed == pytest.approx(1.8)

    def test_get_unknown_voice_returns_defaults(self, settings_file):
        save_voice_tuning("voice-a", 0.4, 1.8, settings_file)
        assert get_voice_tuning("nope", settings_file) == VoiceTuning()

    def test_defaults_when_nothing_saved(self, settings_file):
        assert load_voice_settings(settings_file) == {}
        assert get_voice_tuning("voice-a", settings_file) == VoiceTuning()
        assert get_voice_tuning("voice-a", settings_file).volume == DEFAULT_VOLUME
        assert get_voice_tuning("voice-a", settings_file).speed == DEFAULT_SPEED

    def test_load_returns_all_saved_voices(self, settings_file):
        save_voice_tuning("voice-a", 0.5, 1.0, settings_file)
        save_voice_tuning("voice-b", 0.9, 2.0, settings_file)
        all_tunings = load_voice_settings(settings_file)
        assert set(all_tunings) == {"voice-a", "voice-b"}
        assert all_tunings["voice-a"].volume == pytest.approx(0.5)
        assert all_tunings["voice-b"].speed == pytest.approx(2.0)

    def test_save_overwrites_existing_voice(self, settings_file):
        save_voice_tuning("voice-a", 0.5, 1.0, settings_file)
        save_voice_tuning("voice-a", 0.2, 1.5, settings_file)
        loaded = get_voice_tuning("voice-a", settings_file)
        assert loaded.volume == pytest.approx(0.2)
        assert loaded.speed == pytest.approx(1.5)
        # Only one entry for the voice, not two.
        assert len(load_voice_settings(settings_file)) == 1

    def test_empty_voice_id_raises(self, settings_file):
        with pytest.raises(ValueError):
            save_voice_tuning("", 0.5, 1.0, settings_file)
        with pytest.raises(ValueError):
            save_voice_tuning("   ", 0.5, 1.0, settings_file)

    def test_voice_id_is_stripped(self, settings_file):
        save_voice_tuning("  voice-a  ", 0.5, 1.0, settings_file)
        assert get_voice_tuning("voice-a", settings_file).volume == pytest.approx(0.5)


class TestClamping:
    def test_volume_clamped_to_range(self, settings_file):
        assert save_voice_tuning("a", 5.0, 1.0, settings_file).volume == MAX_VOLUME
        assert save_voice_tuning("b", -3.0, 1.0, settings_file).volume == MIN_VOLUME
        assert save_voice_tuning("c", 0.0, 1.0, settings_file).volume == MIN_VOLUME

    def test_speed_clamped_to_range(self, settings_file):
        assert save_voice_tuning("a", 1.0, 9.0, settings_file).speed == MAX_SPEED
        assert save_voice_tuning("b", 1.0, 0.01, settings_file).speed == MIN_SPEED

    def test_non_numeric_falls_back_to_default(self, settings_file):
        tuning = save_voice_tuning("a", "not-a-number", None, settings_file)
        assert tuning.volume == DEFAULT_VOLUME
        assert tuning.speed == DEFAULT_SPEED

    def test_nan_falls_back_to_default(self, settings_file):
        nan = float("nan")
        tuning = save_voice_tuning("a", nan, nan, settings_file)
        assert tuning.volume == DEFAULT_VOLUME
        assert tuning.speed == DEFAULT_SPEED

    def test_clamped_values_persisted(self, settings_file):
        save_voice_tuning("a", 5.0, 0.01, settings_file)
        loaded = get_voice_tuning("a", settings_file)
        assert loaded.volume == MAX_VOLUME
        assert loaded.speed == MIN_SPEED


class TestMergeWithExistingSettings:
    def test_other_keys_survive_write(self, settings_file):
        settings_file.write_text(
            json.dumps({"output_device": "Speakers", "theme": "dark"}),
            encoding="utf-8",
        )
        save_voice_tuning("voice-a", 0.6, 1.2, settings_file)
        data = json.loads(settings_file.read_text(encoding="utf-8"))
        assert data["output_device"] == "Speakers"
        assert data["theme"] == "dark"
        assert data["voice_settings"]["voice-a"] == {
            "volume": pytest.approx(0.6),
            "speed": pytest.approx(1.2),
        }

    def test_existing_voice_settings_merged_not_replaced(self, settings_file):
        settings_file.write_text(
            json.dumps({"voice_settings": {"voice-old": {"volume": 0.3, "speed": 1.1}}}),
            encoding="utf-8",
        )
        save_voice_tuning("voice-new", 0.8, 1.4, settings_file)
        data = json.loads(settings_file.read_text(encoding="utf-8"))
        assert "voice-old" in data["voice_settings"]
        assert "voice-new" in data["voice_settings"]
        assert data["voice_settings"]["voice-old"]["volume"] == pytest.approx(0.3)

    def test_corrupt_file_treated_as_empty(self, settings_file):
        settings_file.write_text("{not json", encoding="utf-8")
        assert load_voice_settings(settings_file) == {}
        # Reads use safe defaults; edits must not destroy recoverable data.
        from lindoma.core.settings_store import SettingsFormatError
        with pytest.raises(SettingsFormatError):
            save_voice_tuning("voice-a", 0.5, 1.0, settings_file)
        assert settings_file.read_bytes() == b"{not json"

    def test_non_dict_file_treated_as_empty(self, settings_file):
        settings_file.write_text(json.dumps(["a", "b"]), encoding="utf-8")
        assert load_voice_settings(settings_file) == {}

    def test_non_dict_entries_skipped_on_load(self, settings_file):
        settings_file.write_text(
            json.dumps(
                {"voice_settings": {"good": {"volume": 0.5, "speed": 1.0}, "bad": 42}}
            ),
            encoding="utf-8",
        )
        loaded = load_voice_settings(settings_file)
        assert "good" in loaded
        assert "bad" not in loaded

    def test_partial_entry_uses_defaults_for_missing_fields(self, settings_file):
        settings_file.write_text(
            json.dumps({"voice_settings": {"a": {"volume": 0.5}}}),
            encoding="utf-8",
        )
        loaded = get_voice_tuning("a", settings_file)
        assert loaded.volume == pytest.approx(0.5)
        assert loaded.speed == DEFAULT_SPEED


class TestRoundTrip:
    def test_save_load_get_consistent(self, settings_file):
        save_voice_tuning("voice-x", 0.33, 1.77, settings_file)
        assert get_voice_tuning("voice-x", settings_file) == VoiceTuning(
            volume=0.33, speed=1.77
        )
        assert load_voice_settings(settings_file)["voice-x"] == VoiceTuning(
            volume=0.33, speed=1.77
        )

    def test_written_json_shape(self, settings_file):
        save_voice_tuning("voice-x", 0.5, 1.5, settings_file)
        data = json.loads(settings_file.read_text(encoding="utf-8"))
        entry = data["voice_settings"]["voice-x"]
        assert set(entry) == {"volume", "speed"}
        assert isinstance(entry["volume"], float)
        assert isinstance(entry["speed"], float)