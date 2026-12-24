"""Tests for lindoma/voices/model.py."""

import pytest

from lindoma.voices.model import (
    Voice,
    VoiceFilter,
    VoiceGender,
    VoiceQuality,
    VoiceSource,
)

# ─── VoiceSource ───────────────────────────────────────────────


class TestVoiceSource:
    def test_edge_member(self):
        assert VoiceSource.EDGE.value == "edge"

    def test_piper_member(self):
        assert VoiceSource.PIPER.value == "piper"

    def test_kokoro_member(self):
        assert VoiceSource.KOKORO.value == "kokoro"

    def test_str_conversion_edge(self):
        assert str(VoiceSource.EDGE) == "edge"

    def test_from_string(self):
        assert VoiceSource.from_string("edge") == VoiceSource.EDGE
        assert VoiceSource.from_string("piper") == VoiceSource.PIPER
        assert VoiceSource.from_string("kokoro") == VoiceSource.KOKORO

    def test_from_string_case_insensitive(self):
        assert VoiceSource.from_string("EDGE") == VoiceSource.EDGE
        assert VoiceSource.from_string("Piper") == VoiceSource.PIPER

    def test_from_string_invalid(self):
        with pytest.raises(ValueError):
            VoiceSource.from_string("unknown")


# ─── VoiceQuality ──────────────────────────────────────────────


class TestVoiceQuality:
    def test_neural_member(self):
        assert VoiceQuality.NEURAL.value == "neural"

    def test_standard_member(self):
        assert VoiceQuality.STANDARD.value == "standard"

    def test_from_string_neural(self):
        assert VoiceQuality.from_string("neural") == VoiceQuality.NEURAL

    def test_from_string_standard(self):
        assert VoiceQuality.from_string("standard") == VoiceQuality.STANDARD

    def test_from_string_case_insensitive(self):
        assert VoiceQuality.from_string("NEURAL") == VoiceQuality.NEURAL

    def test_from_string_invalid(self):
        with pytest.raises(ValueError):
            VoiceQuality.from_string("unknown")


# ─── VoiceGender ───────────────────────────────────────────────


class TestVoiceGender:
    def test_male_member(self):
        assert VoiceGender.MALE.value == "male"

    def test_female_member(self):
        assert VoiceGender.FEMALE.value == "female"

    def test_from_string_male(self):
        assert VoiceGender.from_string("male") == VoiceGender.MALE

    def test_from_string_female(self):
        assert VoiceGender.from_string("female") == VoiceGender.FEMALE

    def test_from_string_invalid(self):
        with pytest.raises(ValueError):
            VoiceGender.from_string("unknown")


# ─── Voice dataclass ──────────────────────────────────────────


class TestVoice:
    def test_minimal_creation(self):
        v = Voice(
            id="test-1",
            name="Test",
            language="en-US",
            language_name="English",
            source="edge",
            quality="neural",
        )
        assert v.id == "test-1"
        assert v.name == "Test"
        assert v.source == VoiceSource.EDGE
        assert v.quality == VoiceQuality.NEURAL

    def test_full_creation(self):
        v = Voice(
            id="test-2",
            name="TestFull",
            language="en-US",
            language_name="English (US)",
            source="edge",
            quality="neural",
            gender=VoiceGender.FEMALE,
            is_local=False,
            popularity=80,
            download_size_mb=0,
        )
        assert v.gender == VoiceGender.FEMALE
        assert v.is_local is False
        assert v.popularity == 80
        assert v.download_size_mb == 0

    def test_default_values(self):
        v = Voice(
            id="t3",
            name="T",
            language="en",
            language_name="En",
            source="edge",
            quality="neural",
        )
        assert v.gender is None
        assert v.is_local is False
        assert v.popularity == 0
        assert v.download_size_mb == 0

    def test_repr(self):
        v = Voice(
            id="t4",
            name="Test",
            language="en-US",
            language_name="English",
            source="edge",
            quality="neural",
        )
        assert "Voice" in repr(v)
        assert "t4" in repr(v)

    def test_comparison_by_id(self):
        v1 = Voice(
            id="a",
            name="A",
            language="en",
            language_name="En",
            source="edge",
            quality="neural",
        )
        v2 = Voice(
            id="b",
            name="B",
            language="en",
            language_name="En",
            source="edge",
            quality="neural",
        )
        assert v1 < v2

    def test_equality(self):
        v1 = Voice(
            id="same",
            name="X",
            language="en",
            language_name="En",
            source="edge",
            quality="neural",
        )
        v2 = Voice(
            id="same",
            name="X",
            language="en",
            language_name="En",
            source="edge",
            quality="neural",
        )
        assert v1 == v2

    def test_hash_consistency(self):
        v1 = Voice(
            id="hash-test",
            name="X",
            language="en",
            language_name="En",
            source="edge",
            quality="neural",
        )
        v2 = Voice(
            id="hash-test",
            name="X",
            language="en",
            language_name="En",
            source="edge",
            quality="neural",
        )
        assert hash(v1) == hash(v2)

    def test_local_vs_cloud_classification(self):
        local_voice = Voice(
            id="p1",
            name="Local",
            language="ru",
            language_name="Ru",
            source="piper",
            quality="standard",
            is_local=True,
        )
        cloud_voice = Voice(
            id="e1",
            name="Cloud",
            language="en",
            language_name="En",
            source="edge",
            quality="neural",
            is_local=False,
        )
        assert local_voice.is_local is True
        assert cloud_voice.is_local is False


# ─── VoiceFilter dataclass ─────────────────────────────────────


class TestVoiceFilter:
    def test_defaults(self):
        f = VoiceFilter()
        assert f.language is None
        assert f.source is None
        assert f.quality is None
        assert f.gender is None
        assert f.query is None
        assert f.show_local_only is False
        assert f.sort == "recommended"

    def test_custom_filter(self):
        f = VoiceFilter(
            language="ru",
            source="edge",
            quality="neural",
            gender=VoiceGender.FEMALE,
            query="test",
            show_local_only=True,
            sort="rating",
        )
        assert f.language == "ru"
        assert f.source == VoiceSource.EDGE
        assert f.quality == VoiceQuality.NEURAL
        assert f.gender == VoiceGender.FEMALE
        assert f.query == "test"
        assert f.show_local_only is True
        assert f.sort == "rating"

    def test_default_sort_is_recommended(self) -> None:
        assert VoiceFilter().sort == "recommended"
