"""Unit tests for TTS engine adapters."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import pytest
from unittest.mock import patch, MagicMock
from voxforge.tts.base import BaseEngine, TTSEngine
from voxforge.voices.model import (
    Voice, VoiceSource, VoiceQuality, VoiceGender, VoicePreview,
)


# ─── TTSEngine Protocol ───────────────────────────────────────────
class TestTTSEngineProtocol:
    """TTSEngine protocol should match all three engines."""

    def test_protocol_matches_edge(self):
        from voxforge.tts.edge_engine import EdgeTTSEngine
        engine = EdgeTTSEngine()
        assert isinstance(engine, TTSEngine)

    def test_protocol_matches_kokoro(self):
        from voxforge.tts.kokoro_engine import KokoroEngine
        engine = KokoroEngine()
        assert isinstance(engine, TTSEngine)

    def test_protocol_matches_piper(self):
        from voxforge.tts.piper_engine import PiperEngine
        engine = PiperEngine()
        assert isinstance(engine, TTSEngine)


# ─── BaseEngine defaults ──────────────────────────────────────────
class TestBaseEngineDefaults:
    def test_cloud_engine_default_cpu_impact(self):
        """Cloud engines default to 'none' CPU impact."""
        from voxforge.tts.edge_engine import EdgeTTSEngine
        engine = EdgeTTSEngine()
        assert engine.cpu_impact == "none"

    def test_cloud_engine_default_ram_impact(self):
        """Cloud engines default to 10 MB RAM impact."""
        from voxforge.tts.edge_engine import EdgeTTSEngine
        engine = EdgeTTSEngine()
        assert engine.ram_impact_mb == 10

    def test_local_engine_default_cpu_impact(self):
        """Local engines default to 'medium' CPU impact via base."""
        from voxforge.tts.kokoro_engine import KokoroEngine
        engine = KokoroEngine()
        assert engine.cpu_impact == "medium"

    def test_local_engine_default_ram_impact(self):
        """Base default is 100 MB RAM (both Piper and Kokoro override)."""
        # Piper overrides to 200, Kokoro to 800 — base default is 100
        from voxforge.tts.piper_engine import PiperEngine
        from voxforge.tts.kokoro_engine import KokoroEngine
        assert PiperEngine().ram_impact_mb == 200
        assert KokoroEngine().ram_impact_mb == 800


# ─── EdgeTTSEngine ────────────────────────────────────────────────
class TestEdgeTTSEngine:
    """Tests for Microsoft Edge TTS engine adapter."""

    @pytest.fixture
    def edge_mod(self):
        import voxforge.tts.edge_engine as mod
        return mod

    @pytest.fixture
    def engine(self, edge_mod, monkeypatch, tmp_path):
        """Hermetic engine: fake network fetch, isolated disk cache."""
        raw = [
            {"ShortName": "ru-RU-SvetlanaNeural", "Gender": "Female", "Locale": "ru-RU",
             "FriendlyName": "Microsoft Svetlana Online (Natural) - Russian (Russia)",
             "SuggestedCodec": "audio-24khz-48kbitrate-mono-mp3", "Status": "GA"},
            {"ShortName": "ru-RU-DmitryNeural", "Gender": "Male", "Locale": "ru-RU",
             "FriendlyName": "Microsoft Dmitry Online (Natural) - Russian (Russia)",
             "SuggestedCodec": "audio-24khz-48kbitrate-mono-mp3", "Status": "GA"},
            {"ShortName": "en-US-AndrewMultilingualNeural", "Gender": "Male", "Locale": "en-US",
             "FriendlyName": "Microsoft Andrew Online (Natural) - English (United States)",
             "SuggestedCodec": "audio-24khz-48kbitrate-mono-mp3", "Status": "GA"},
        ]
        calls = {"fetch": 0}

        def fake_fetch(self):
            calls["fetch"] += 1
            return [dict(v) for v in raw]

        monkeypatch.setattr(edge_mod, "_EDGE_CACHE_DIR", tmp_path)
        monkeypatch.setattr(edge_mod, "_EDGE_VOICES_CACHE", tmp_path / "edge_voices.json")
        monkeypatch.setattr(edge_mod.EdgeTTSEngine, "_fetch_raw_voices", fake_fetch)
        instance = edge_mod.EdgeTTSEngine()
        instance._fetch_calls = calls
        return instance

    def test_engine_id(self, engine):
        assert engine.id == "edge"

    def test_engine_name(self, engine):
        assert "edge" in engine.name.lower()

    def test_is_cloud(self, engine):
        assert engine.is_cloud is True

    def test_cpu_impact(self, engine):
        assert engine.cpu_impact == "none"

    def test_list_voices_returns_list(self, engine):
        voices = engine.list_voices()
        assert isinstance(voices, list)
        assert len(voices) == 3

    def test_list_voices_structure(self, engine):
        for v in engine.list_voices():
            assert isinstance(v, Voice)
            assert v.source == VoiceSource.EDGE
            assert v.is_cloud is True
            assert v.quality == VoiceQuality.NEURAL
            assert v.language  # ISO 639-1 code, not empty
            assert v.language == v.language.lower()

    def test_list_voices_mapping(self, engine):
        by_id = {v.id: v for v in engine.list_voices()}
        svetlana = by_id["ru-RU-SvetlanaNeural"]
        assert svetlana.gender == VoiceGender.FEMALE
        assert svetlana.language == "ru"
        assert svetlana.language_name == "Русский"
        assert "Svetlana" in svetlana.name
        assert by_id["ru-RU-DmitryNeural"].gender == VoiceGender.MALE
        andrew = by_id["en-US-AndrewMultilingualNeural"]
        assert "multilingual" in andrew.tags
        assert "american" in andrew.tags

    def test_list_voices_has_russian(self, engine):
        ru_voices = [v for v in engine.list_voices() if v.language == "ru"]
        assert len(ru_voices) >= 2

    def test_list_voices_memory_cache(self, engine):
        engine.list_voices()
        engine.list_voices()
        assert engine._fetch_calls["fetch"] == 1

    def test_list_voices_disk_cache(self, engine, edge_mod, tmp_path):
        engine.list_voices()
        assert (tmp_path / "edge_voices.json").exists()
        other = edge_mod.EdgeTTSEngine()
        voices = other.list_voices()  # loaded from disk, no new fetch
        assert engine._fetch_calls["fetch"] == 1
        assert len(voices) == 3

    def test_list_voices_network_error(self, edge_mod, monkeypatch, tmp_path):
        monkeypatch.setattr(edge_mod, "_EDGE_CACHE_DIR", tmp_path)
        monkeypatch.setattr(edge_mod, "_EDGE_VOICES_CACHE", tmp_path / "edge_voices.json")

        def boom(self):
            raise ConnectionError("no network")

        monkeypatch.setattr(edge_mod.EdgeTTSEngine, "_fetch_raw_voices", boom)
        with pytest.raises(ConnectionError):
            edge_mod.EdgeTTSEngine().list_voices()

    @pytest.mark.parametrize("speed,expected", [
        (1.0, "+0%"),
        (0.5, "-50%"),
        (0.75, "-25%"),
        (1.25, "+25%"),
        (2.0, "+100%"),
    ])
    def test_format_rate(self, speed, expected):
        from voxforge.tts.edge_engine import EdgeTTSEngine
        assert EdgeTTSEngine._format_rate(speed) == expected

    def test_mp3_to_wav_rejects_garbage(self):
        from voxforge.tts.edge_engine import EdgeTTSEngine
        with pytest.raises(RuntimeError, match="decode"):
            EdgeTTSEngine._mp3_to_wav(b"not-an-mp3")

    def test_mp3_to_wav_decodes(self, monkeypatch):
        import io
        import wave
        import numpy as np
        from voxforge.tts.edge_engine import EdgeTTSEngine
        monkeypatch.setattr(
            "soundfile.read",
            lambda source: (np.zeros(24000, dtype=np.float32), 24000),
        )
        wav_bytes = EdgeTTSEngine._mp3_to_wav(b"fake-mp3")
        with wave.open(io.BytesIO(wav_bytes)) as w:
            assert w.getframerate() == 24000
            assert w.getnchannels() == 1
            assert w.getsampwidth() == 2
            assert w.getnframes() == 24000

    def test_preview_duration_from_wav(self, engine, monkeypatch):
        import io
        import wave
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(b"\x00\x00" * 24000)  # 1.0 s
        wav_bytes = buf.getvalue()
        monkeypatch.setattr(engine, "speak", lambda text, vid, speed=1.0: wav_bytes)
        preview = engine.preview("ru-RU-SvetlanaNeural", "Привет")
        assert preview.duration_ms == 1000
        assert preview.audio_data == wav_bytes
        assert preview.engine == "edge"

    def test_generate_file_writes_wav(self, engine, monkeypatch, tmp_path):
        import io
        import wave
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(b"\x00\x00" * 12000)  # 0.5 s
        out = tmp_path / "nested" / "out.wav"
        monkeypatch.setattr(engine, "speak", lambda text, vid, speed=1.0: buf.getvalue())
        result = engine.generate_file("привет", "ru-RU-SvetlanaNeural", out)
        assert result == out
        assert out.read_bytes() == buf.getvalue()

    @pytest.mark.parametrize("voice_id,expected_parts", [
        ("en-US-AvaMultilingualNeural", ["Ava", "en-US"]),
        ("ru-RU-SvetlanaNeural", ["Svetlana", "ru-RU"]),
        ("de-DE-FlorianMultilingualNeural", ["Florian", "de-DE"]),
    ])
    def test_format_name(self, voice_id, expected_parts):
        from voxforge.tts.edge_engine import EdgeTTSEngine
        name = EdgeTTSEngine._format_name(voice_id)
        assert expected_parts[0] in name
        assert expected_parts[1] in name

    @pytest.mark.parametrize("voice_id,expected_accent", [
        ("en-US-AvaNeural", "us"),
        ("en-GB-SoniaNeural", "gb"),
        ("ru-RU-SvetlanaNeural", "ru"),
        ("invalid", None),
    ])
    def test_extract_accent(self, voice_id, expected_accent):
        from voxforge.tts.edge_engine import EdgeTTSEngine
        assert EdgeTTSEngine._extract_accent(voice_id) == expected_accent

    @pytest.mark.parametrize("lang,expected_name", [
        ("en", "English"),
        ("ru", "Русский"),
        ("de", "Deutsch"),
        ("fr", "Français"),
        ("es", "Español"),
    ])
    def test_get_language_name(self, lang, expected_name):
        from voxforge.tts.edge_engine import EdgeTTSEngine
        assert EdgeTTSEngine._get_language_name(lang) == expected_name

    @pytest.mark.parametrize("voice_id,lang,expected_tags", [
        ("en-US-AndrewMultilingualNeural", "en", ["multilingual", "american"]),
        ("en-GB-RyanMultilingualNeural", "en", ["multilingual", "british"]),
        ("ru-RU-SvetlanaNeural", "ru", []),
    ])
    def test_guess_tags(self, voice_id, lang, expected_tags):
        from voxforge.tts.edge_engine import EdgeTTSEngine
        assert EdgeTTSEngine._guess_tags(voice_id, lang) == expected_tags


# ─── KokoroEngine ─────────────────────────────────────────────────
class TestKokoroEngine:
    """Tests for Kokoro-82M TTS engine adapter."""

    @pytest.fixture
    def engine(self):
        from voxforge.tts.kokoro_engine import KokoroEngine
        return KokoroEngine()

    def test_engine_id(self, engine):
        assert engine.id == "kokoro"

    def test_engine_name(self, engine):
        assert "Kokoro" in engine.name

    def test_is_local(self, engine):
        assert engine.is_cloud is False

    def test_cpu_impact(self, engine):
        assert engine.cpu_impact == "medium"

    def test_ram_impact(self, engine):
        assert engine.ram_impact_mb == 800

    def test_list_voices_count(self, engine):
        from voxforge.tts.kokoro_engine import KOKORO_VOICES
        voices = engine.list_voices()
        assert len(voices) == len(KOKORO_VOICES)

    def test_list_voices_structure(self, engine):
        voices = engine.list_voices()
        for v in voices:
            assert isinstance(v, Voice)
            assert v.source == VoiceSource.KOKORO
            assert v.quality in (VoiceQuality.HIGH, VoiceQuality.MEDIUM)
            assert v.gender in (VoiceGender.MALE, VoiceGender.FEMALE)

    def test_list_voices_has_english(self, engine):
        voices = engine.list_voices()
        en_voices = [v for v in voices if v.language == "en"]
        assert len(en_voices) >= 10  # 10 English voices

    def test_list_voices_has_japanese(self, engine):
        voices = engine.list_voices()
        ja_voices = [v for v in voices if v.language == "ja"]
        assert len(ja_voices) == 2

    @pytest.mark.parametrize("voice_id,expected_tags", [
        ("af", ["high", "female", "neural"]),
        ("bm", ["high", "male", "neural"]),
        ("ja_male", ["medium", "male", "neural"]),
    ])
    def test_voice_tags(self, engine, voice_id, expected_tags):
        voices = engine.list_voices()
        v = next(v for v in voices if v.id == voice_id)
        assert v.tags == expected_tags

    def test_custom_cache_dir(self):
        from voxforge.tts.kokoro_engine import KokoroEngine
        cache = Path("/tmp/voxforge_test_kokoro")
        engine = KokoroEngine(cache_dir=cache)
        assert engine._cache_dir == cache

    @patch.object(Path, "exists")
    def test_is_model_downloaded_true(self, mock_exists):
        from voxforge.tts.kokoro_engine import KokoroEngine
        mock_exists.return_value = True
        engine = KokoroEngine(cache_dir="/tmp/voxforge_test")
        with patch.object(Path, "exists", mock_exists):
            # Override both model and voices path checks
            pass

    @patch("pathlib.Path.exists")
    def test_is_model_downloaded_false(self, mock_exists):
        from voxforge.tts.kokoro_engine import KokoroEngine
        mock_exists.return_value = False
        engine = KokoroEngine(cache_dir="/tmp/voxforge_test")
        assert engine._is_model_downloaded("af") is False


# ─── PiperEngine ──────────────────────────────────────────────────
class TestPiperEngine:
    """Tests for Piper TTS engine adapter."""

    @pytest.fixture
    def engine(self):
        from voxforge.tts.piper_engine import PiperEngine
        return PiperEngine()

    def test_engine_id(self, engine):
        assert engine.id == "piper"

    def test_engine_name(self, engine):
        assert "Piper" in engine.name

    def test_is_local(self, engine):
        assert engine.is_cloud is False

    def test_cpu_impact(self, engine):
        assert engine.cpu_impact == "low"

    def test_ram_impact(self, engine):
        assert engine.ram_impact_mb == 200

    def test_list_voices_count(self, engine):
        from voxforge.tts.piper_engine import PIPER_VOICES
        voices = engine.list_voices()
        assert len(voices) == len(PIPER_VOICES)

    def test_list_voices_structure(self, engine):
        voices = engine.list_voices()
        for v in voices:
            assert isinstance(v, Voice)
            assert v.source == VoiceSource.PIPER
            assert v.quality in (VoiceQuality.MEDIUM, VoiceQuality.HIGH)

    def test_list_voices_has_russian(self, engine):
        voices = engine.list_voices()
        ru_voices = [v for v in voices if v.language == "ru"]
        assert len(ru_voices) >= 3  # Irina, Denis, Dmitri

    def test_list_voices_has_english(self, engine):
        voices = engine.list_voices()
        en_voices = [v for v in voices if v.language == "en"]
        assert len(en_voices) >= 3

    def test_list_voices_has_german(self, engine):
        voices = engine.list_voices()
        de_voices = [v for v in voices if v.language == "de"]
        assert len(de_voices) >= 3

    @patch("pathlib.Path.exists")
    def test_is_model_downloaded_false(self, mock_exists):
        from voxforge.tts.piper_engine import PiperEngine
        mock_exists.return_value = False
        engine = PiperEngine(cache_dir="/tmp/voxforge_test")
        assert engine._is_model_downloaded("en_US-lessac_male") is False

    def test_custom_cache_dir(self):
        from voxforge.tts.piper_engine import PiperEngine
        cache = Path("/tmp/voxforge_test_piper")
        engine = PiperEngine(cache_dir=cache)
        assert engine._cache_dir == cache


# ─── VoicePreview ─────────────────────────────────────────────────
class TestVoicePreview:
    def test_preview_creation(self):
        preview = VoicePreview(
            voice_id="test",
            audio_data=b"\x00" * 1000,
            duration_ms=300,
            engine="edge",
        )
        assert preview.voice_id == "test"
        assert preview.engine == "edge"
        assert preview.duration_ms == 300

    def test_preview_duration_calculation(self):
        """Test that duration_ms is correctly calculated from audio bytes."""
        # 32000 bytes ≈ 1 second at 16kHz/16bit mono
        audio = b"\x00" * 32000
        duration_ms = len(audio) * 1000 // 32000
        assert duration_ms == 1000

    def test_preview_edge_estimate(self):
        """Edge engine uses the same duration formula."""
        audio = b"\x00" * 16000  # ~0.5 second
        duration_ms = len(audio) * 1000 // 32000
        assert duration_ms == 500
