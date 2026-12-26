"""Tests for the community voice index (step B1).

Covers the four groups required by the spec:
- schema validation (every seed voice is valid against the JSON schema and the
  pydantic model),
- ``filter_voices`` with different parameter combinations,
- ``get_voice`` for existing and non-existing IDs,
- ``load_voice_index`` returning 17 Piper + 57 Kokoro + 315 Edge + 34 Silero = 423 voices.
"""

from __future__ import annotations

import json

import jsonschema
import pytest

from lindoma.voices.index import (
    INDEX_PATH,
    SCHEMA_PATH,
    VoiceMetadata,
    filter_voices,
    get_voice,
    load_voice_index,
    validate_voice_metadata,
)


def _load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _load_raw() -> list[dict]:
    return json.loads(INDEX_PATH.read_text(encoding="utf-8"))


class TestLoadVoiceIndex:
    def test_returns_all_voices(self):
        voices = load_voice_index()
        assert len(voices) == 423

    def test_17_piper_57_kokoro_and_315_edge(self):
        voices = load_voice_index()
        piper = [v for v in voices if v.engine == "piper"]
        edge = [v for v in voices if v.engine == "edge"]
        kokoro = [v for v in voices if v.engine == "kokoro"]
        assert len(piper) == 17
        assert len(edge) == 315
        assert len(kokoro) == 57

    def test_silero_keeps_both_voice_families_and_licenses(self):
        from lindoma.tts.silero_engine import CIS_VOICE_IDS, SILERO_VOICE_IDS

        silero = {v.voice_id: v for v in filter_voices(engine="silero")}
        assert len(SILERO_VOICE_IDS) == 5
        assert len(CIS_VOICE_IDS) == 29
        assert set(silero) == set(SILERO_VOICE_IDS) | set(CIS_VOICE_IDS)
        for vid in SILERO_VOICE_IDS:
            assert silero[vid].license == "CC-BY-NC-SA-4.0"
        for vid in CIS_VOICE_IDS:
            assert silero[vid].license == "MIT"

    def test_voice_ids_are_unique(self):
        voices = load_voice_index()
        ids = [v.voice_id for v in voices]
        assert len(ids) == len(set(ids))

    def test_all_entries_are_voice_metadata(self):
        voices = load_voice_index()
        assert all(isinstance(v, VoiceMetadata) for v in voices)

    def test_piper_voices_have_download_url_and_apache_license(self):
        piper = filter_voices(engine="piper")
        assert len(piper) == 17
        for v in piper:
            assert v.license == "Apache-2.0"
            assert v.download_url is not None
            assert v.download_url.startswith("https://huggingface.co/rhasspy/piper-voices/")
            assert v.download_url.endswith(".onnx?download=true")
            assert v.download_size_mb > 0

    def test_edge_voices_have_mit_like_license_and_no_download(self):
        edge = filter_voices(engine="edge")
        assert len(edge) == 315
        for v in edge:
            assert v.license == "MIT-like"
            assert v.download_url is None
            assert v.download_size_mb == 0.0
            assert v.sample_rate == 24000

    def test_kokoro_voices_have_apache_license_and_shared_model(self):
        kokoro = filter_voices(engine="kokoro")
        assert len(kokoro) == 57
        for v in kokoro:
            if v.voice_id.startswith("kokoro_ru_"):
                assert v.license == "OpenRAIL" and v.download_url is None
                continue
            assert v.license == "Apache-2.0"
            assert v.quality == "high"
            assert v.sample_rate == 24000
            assert v.download_url is not None
            assert v.download_url.startswith(
                "https://github.com/thewh1teagle/kokoro-onnx/releases/"
            )
            # one shared model + voices file, not a per-voice download
            assert v.download_size_mb == 0.0


class TestSchemaValidation:
    def test_schema_file_is_valid_json(self):
        schema = _load_schema()
        assert schema["type"] == "object"
        assert "voice_id" in schema["required"]

    def test_all_seed_voices_match_json_schema(self):
        schema = _load_schema()
        checker = jsonschema.FormatChecker()
        for entry in _load_raw():
            jsonschema.validate(entry, schema, format_checker=checker)

    def test_all_seed_voices_pass_pydantic_validation(self):
        for entry in _load_raw():
            assert validate_voice_metadata(entry) is True

    def test_valid_entry_returns_true(self):
        entry = _load_raw()[0]
        assert validate_voice_metadata(entry) is True

    @pytest.mark.parametrize(
        "mutate",
        [
            lambda d: d.pop("voice_id"),  # missing required field
            lambda d: d.update(engine="silk"),  # engine not in enum
            lambda d: d.update(gender="robot"),  # gender not in enum
            lambda d: d.update(quality="ultra"),  # quality not in enum
            lambda d: d.update(language="russ"),  # language pattern fails (4 letters)
            lambda d: d.update(sample_rate="fast"),  # sample_rate not int
            lambda d: d.update(extra_field=1),  # additionalProperties=false
        ],
    )
    def test_invalid_entries_rejected(self, mutate):
        entry = dict(_load_raw()[0])
        mutate(entry)
        assert validate_voice_metadata(entry) is False


class TestFilterVoices:
    def test_no_args_returns_all(self):
        assert len(filter_voices()) == 423

    def test_filter_by_engine_piper(self):
        result = filter_voices(engine="piper")
        assert len(result) == 17
        assert all(v.engine == "piper" for v in result)

    def test_filter_by_engine_edge(self):
        result = filter_voices(engine="edge")
        assert len(result) == 315
        assert all(v.engine == "edge" for v in result)

    def test_filter_by_engine_kokoro(self):
        result = filter_voices(engine="kokoro")
        assert len(result) == 57
        assert all(v.engine == "kokoro" for v in result)

    def test_filter_by_language_ru(self):
        result = filter_voices(language="ru")
        assert len(result) == 42
        assert all(v.language == "ru" for v in result)

    def test_filter_by_language_en(self):
        result = filter_voices(language="en")
        assert len(result) == 78
        assert all(v.language == "en" for v in result)

    def test_filter_by_language_es(self):
        result = filter_voices(language="es")
        assert len(result) == 49
        assert all(v.language == "es" for v in result)

    def test_filter_by_quality_high(self):
        result = filter_voices(quality="high")
        assert len(result) == 408
        assert all(v.quality == "high" for v in result)

    def test_filter_by_quality_medium(self):
        result = filter_voices(quality="medium")
        assert len(result) == 15
        assert all(v.quality == "medium" for v in result)

    def test_filter_by_quality_low_is_empty(self):
        assert filter_voices(quality="low") == []

    def test_filter_engine_and_language(self):
        result = filter_voices(engine="piper", language="ru")
        assert len(result) == 3
        assert all(v.engine == "piper" and v.language == "ru" for v in result)

    def test_filter_engine_and_quality_edge(self):
        result = filter_voices(engine="edge", quality="high")
        assert len(result) == 315
        assert all(v.engine == "edge" and v.quality == "high" for v in result)

    def test_filter_engine_and_quality_piper(self):
        result = filter_voices(engine="piper", quality="high")
        assert len(result) == 2
        assert all(v.engine == "piper" and v.quality == "high" for v in result)

    def test_filter_language_and_quality(self):
        result = filter_voices(language="ru", quality="high")
        assert len(result) == 39
        assert all(v.language == "ru" and v.quality == "high" for v in result)

    def test_filter_all_three_parameters(self):
        result = filter_voices(engine="piper", language="ru", quality="medium")
        assert len(result) == 3
        assert all(
            v.engine == "piper" and v.language == "ru" and v.quality == "medium"
            for v in result
        )

    def test_filter_all_three_no_match(self):
        assert filter_voices(engine="piper", language="ru", quality="high") == []


class TestGetVoice:
    def test_get_existing_piper_voice(self):
        voice = get_voice("ru_RU-irina-medium")
        assert voice is not None
        assert voice.engine == "piper"
        assert voice.language == "ru"
        assert voice.gender == "female"
        assert voice.quality == "medium"
        assert voice.sample_rate == 22050
        assert voice.license == "Apache-2.0"

    def test_get_existing_edge_voice(self):
        voice = get_voice("af-ZA-AdriNeural")
        assert voice is not None
        assert voice.engine == "edge"
        assert voice.language == "af"
        assert voice.gender == "female"
        assert voice.license == "MIT-like"

    def test_get_existing_kokoro_voice(self):
        voice = get_voice("af_heart")
        assert voice is not None
        assert voice.engine == "kokoro"
        assert voice.language == "en"
        assert voice.gender == "female"
        assert voice.quality == "high"
        assert voice.sample_rate == 24000
        assert voice.license == "Apache-2.0"

    def test_get_three_letter_language_voice(self):
        voice = get_voice("fil-PH-AngeloNeural")
        assert voice is not None
        assert voice.language == "fil"

    def test_get_nonexistent_voice_returns_none(self):
        assert get_voice("no-such-voice") is None

    def test_get_empty_string_returns_none(self):
        assert get_voice("") is None

    def test_get_voice_case_sensitive(self):
        assert get_voice("RU_RU-IRINA-MEDIUM") is None

def test_get_voice_rejects_non_identifier_ids():
    """Low-trio: voice_id — only [A-Za-z0-9_-]+, else None."""
    assert get_voice("../../etc/passwd") is None
    assert get_voice("ru_RU-irina (копия)") is None
    assert get_voice("a" * 200) is None
