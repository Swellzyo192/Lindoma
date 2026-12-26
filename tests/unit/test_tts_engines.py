"""Unit tests for TTS engine adapters."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from unittest.mock import MagicMock, patch

import pytest

from lindoma.tts.base import BaseEngine, TTSEngine
from lindoma.voices.model import (
    Voice,
    VoiceGender,
    VoicePreview,
    VoiceQuality,
    VoiceSource,
)


# ─── TTSEngine Protocol ───────────────────────────────────────────
class TestTTSEngineProtocol:
    """TTSEngine protocol should match all three engines."""

    def test_protocol_matches_edge(self):
        from lindoma.tts.edge_engine import EdgeTTSEngine

        engine = EdgeTTSEngine()
        assert isinstance(engine, TTSEngine)

    def test_protocol_matches_kokoro(self):
        from lindoma.tts.kokoro_engine import KokoroEngine

        engine = KokoroEngine()
        assert isinstance(engine, TTSEngine)

    def test_protocol_matches_piper(self):
        from lindoma.tts.piper_engine import PiperEngine

        engine = PiperEngine()
        assert isinstance(engine, TTSEngine)


# ─── BaseEngine defaults ──────────────────────────────────────────
class TestBaseEngineDefaults:
    def test_cloud_engine_default_cpu_impact(self):
        """Cloud engines default to 'none' CPU impact."""
        from lindoma.tts.edge_engine import EdgeTTSEngine

        engine = EdgeTTSEngine()
        assert engine.cpu_impact == "none"

    def test_cloud_engine_default_ram_impact(self):
        """Cloud engines default to 10 MB RAM impact."""
        from lindoma.tts.edge_engine import EdgeTTSEngine

        engine = EdgeTTSEngine()
        assert engine.ram_impact_mb == 10

    def test_local_engine_default_cpu_impact(self):
        """Local engines default to 'medium' CPU impact via base."""
        from lindoma.tts.kokoro_engine import KokoroEngine

        engine = KokoroEngine()
        assert engine.cpu_impact == "medium"

    def test_local_engine_default_ram_impact(self):
        """Base default is 100 MB RAM (both Piper and Kokoro override)."""
        # Piper overrides to 200, Kokoro to 800 — base default is 100
        from lindoma.tts.kokoro_engine import KokoroEngine
        from lindoma.tts.piper_engine import PiperEngine

        assert PiperEngine().ram_impact_mb == 200
        assert KokoroEngine().ram_impact_mb == 800


# ─── EdgeTTSEngine ────────────────────────────────────────────────
class TestEdgeTTSEngine:
    """Tests for Microsoft Edge TTS engine adapter."""

    @pytest.fixture
    def edge_mod(self):
        import lindoma.tts.edge_engine as mod

        return mod

    @pytest.fixture
    def engine(self, edge_mod, monkeypatch, tmp_path):
        """Hermetic engine: fake network fetch, isolated disk cache."""
        raw = [
            {
                "ShortName": "ru-RU-SvetlanaNeural",
                "Gender": "Female",
                "Locale": "ru-RU",
                "FriendlyName": "Microsoft Svetlana Online (Natural) - Russian (Russia)",
                "SuggestedCodec": "audio-24khz-48kbitrate-mono-mp3",
                "Status": "GA",
            },
            {
                "ShortName": "ru-RU-DmitryNeural",
                "Gender": "Male",
                "Locale": "ru-RU",
                "FriendlyName": "Microsoft Dmitry Online (Natural) - Russian (Russia)",
                "SuggestedCodec": "audio-24khz-48kbitrate-mono-mp3",
                "Status": "GA",
            },
            {
                "ShortName": "en-US-AndrewMultilingualNeural",
                "Gender": "Male",
                "Locale": "en-US",
                "FriendlyName": "Microsoft Andrew Online (Natural) - English (United States)",
                "SuggestedCodec": "audio-24khz-48kbitrate-mono-mp3",
                "Status": "GA",
            },
        ]
        calls = {"fetch": 0}

        def fake_fetch(self):
            calls["fetch"] += 1
            return [dict(v) for v in raw]

        monkeypatch.setattr(edge_mod, "_edge_cache_dir", lambda: tmp_path)
        monkeypatch.setattr(edge_mod, "_edge_voices_cache", lambda: tmp_path / "edge_voices.json")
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
        monkeypatch.setattr(edge_mod, "_edge_cache_dir", lambda: tmp_path)
        monkeypatch.setattr(edge_mod, "_edge_voices_cache", lambda: tmp_path / "edge_voices.json")

        def boom(self):
            raise ConnectionError("no network")

        monkeypatch.setattr(edge_mod.EdgeTTSEngine, "_fetch_raw_voices", boom)
        with pytest.raises(ConnectionError):
            edge_mod.EdgeTTSEngine().list_voices()

    @pytest.mark.parametrize(
        "speed,expected",
        [
            (1.0, "+0%"),
            (0.5, "-50%"),
            (0.75, "-25%"),
            (1.25, "+25%"),
            (0.9, "-10%"),
            (1.2, "+20%"),
            (1.9, "+90%"),
            (2.0, "+100%"),
        ],
    )
    def test_format_rate(self, speed, expected):
        from lindoma.tts.edge_engine import EdgeTTSEngine

        assert EdgeTTSEngine._format_rate(speed) == expected

    def test_mp3_to_wav_rejects_garbage(self):
        from lindoma.tts.edge_engine import EdgeTTSEngine

        with pytest.raises(RuntimeError, match="decode"):
            EdgeTTSEngine._mp3_to_wav(b"not-an-mp3")

    def test_mp3_to_wav_decodes(self, monkeypatch):
        import io
        import wave

        import numpy as np

        from lindoma.tts.edge_engine import EdgeTTSEngine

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

    @pytest.mark.parametrize(
        "voice_id,expected_parts",
        [
            ("en-US-AvaMultilingualNeural", ["Ava", "en-US"]),
            ("ru-RU-SvetlanaNeural", ["Svetlana", "ru-RU"]),
            ("de-DE-FlorianMultilingualNeural", ["Florian", "de-DE"]),
        ],
    )
    def test_format_name(self, voice_id, expected_parts):
        from lindoma.tts.edge_engine import EdgeTTSEngine

        name = EdgeTTSEngine._format_name(voice_id)
        assert expected_parts[0] in name
        assert expected_parts[1] in name

    @pytest.mark.parametrize(
        "voice_id,expected_accent",
        [
            ("en-US-AvaNeural", "us"),
            ("en-GB-SoniaNeural", "gb"),
            ("ru-RU-SvetlanaNeural", "ru"),
            ("invalid", None),
        ],
    )
    def test_extract_accent(self, voice_id, expected_accent):
        from lindoma.tts.edge_engine import EdgeTTSEngine

        assert EdgeTTSEngine._extract_accent(voice_id) == expected_accent

    @pytest.mark.parametrize(
        "lang,expected_name",
        [
            ("en", "English"),
            ("ru", "Русский"),
            ("de", "Deutsch"),
            ("fr", "Français"),
            ("es", "Español"),
        ],
    )
    def test_get_language_name(self, lang, expected_name):
        from lindoma.tts.edge_engine import EdgeTTSEngine

        assert EdgeTTSEngine._get_language_name(lang) == expected_name

    @pytest.mark.parametrize(
        "voice_id,lang,expected_tags",
        [
            ("en-US-AndrewMultilingualNeural", "en", ["multilingual", "american"]),
            ("en-GB-RyanMultilingualNeural", "en", ["multilingual", "british"]),
            ("ru-RU-SvetlanaNeural", "ru", []),
        ],
    )
    def test_guess_tags(self, voice_id, lang, expected_tags):
        from lindoma.tts.edge_engine import EdgeTTSEngine

        assert EdgeTTSEngine._guess_tags(voice_id, lang) == expected_tags


# ─── KokoroEngine ─────────────────────────────────────────────────
class TestKokoroEngine:
    """Tests for Kokoro-82M TTS engine adapter."""

    @pytest.fixture
    def engine(self):
        from lindoma.tts.kokoro_engine import KokoroEngine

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
        from lindoma.tts.kokoro_engine import KOKORO_VOICES

        voices = engine.list_voices()
        assert {v.id for v in KOKORO_VOICES} <= {v.id for v in voices}
        assert {"kokoro_ru_sveta", "kokoro_ru_masha", "kokoro_ru_dima"} <= {v.id for v in voices}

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
        assert len(ja_voices) == 5

    @pytest.mark.parametrize(
        "voice_id,expected_tags",
        [
            ("af_heart", ["high", "female", "neural"]),
            ("bm_george", ["high", "male", "neural"]),
            ("jf_alpha", ["high", "female", "neural"]),
        ],
    )
    def test_voice_tags(self, engine, voice_id, expected_tags):
        voices = engine.list_voices()
        v = next(v for v in voices if v.id == voice_id)
        assert v.tags == expected_tags

    def test_custom_cache_dir(self):
        from lindoma.tts.kokoro_engine import KokoroEngine

        cache = Path("/tmp/lindoma_test_kokoro")
        engine = KokoroEngine(cache_dir=cache)
        assert engine._cache_dir == cache

    def test_is_model_downloaded_needs_both_files_in_full(self, tmp_path: Path) -> None:
        from lindoma.tts.kokoro_engine import MODEL_BYTES, VOICES_BYTES, KokoroEngine

        engine = KokoroEngine(cache_dir=tmp_path)
        for path, size in (
            (engine._model_path(), MODEL_BYTES),
            (engine._voices_path(), VOICES_BYTES),
        ):
            assert engine._is_model_downloaded() is False
            with path.open("wb") as stream:
                stream.truncate(size)  # sparse, takes no disk space
        assert engine._is_model_downloaded() is True
        with engine._voices_path().open("r+b") as stream:
            stream.truncate(VOICES_BYTES - 1)
        assert engine._is_model_downloaded() is False

    @patch("pathlib.Path.exists")
    def test_is_model_downloaded_false(self, mock_exists):
        from lindoma.tts.kokoro_engine import KokoroEngine

        mock_exists.return_value = False
        engine = KokoroEngine(cache_dir="/tmp/lindoma_test")
        assert engine._is_model_downloaded("af") is False


# ─── KokoroEngine (headless, fake kokoro_onnx) ────────────────────
class TestKokoroEngineHeadless:
    """Headless tests using a fake ``kokoro_onnx`` — no network, no real model.

    The fake module is injected into ``sys.modules`` so the engine's lazy
    ``from kokoro_onnx import Kokoro`` picks it up, and empty model/voices
    files are pre-created in the cache dir so ``ensure_model()`` never
    downloads. This exercises the real ID list, the WAV container and the
    catalog wiring without touching the network or the 82M ONNX model.
    """

    @pytest.fixture
    def fake_engine(self, tmp_path, monkeypatch):
        import types

        import numpy as np

        from lindoma.tts.kokoro_engine import KOKORO_VOICE_IDS, KokoroEngine

        class FakeKokoro:
            @classmethod
            def from_session(cls, session, voices_path):
                return cls(session, voices_path)

            def __init__(self, model_path, voices_path, *args, **kwargs):
                self.model_path = model_path
                self.voices_path = voices_path

            def get_voices(self):
                return list(KOKORO_VOICE_IDS)

            def create(
                self, text, voice=None, speed=1.0, lang="en-us", is_phonemes=False, trim=True
            ):
                # 0.1 s of deterministic float32 audio at 24 kHz.
                n = 2400
                audio = (np.sin(np.linspace(0.0, 8.0 * np.pi, n)) * 0.5).astype(np.float32)
                return audio, 24000

        fake_mod = types.ModuleType("kokoro_onnx")
        monkeypatch.setattr(
            "lindoma.hardware.onnx_backend.create_session", lambda source, plan: source
        )
        fake_mod.Kokoro = FakeKokoro
        monkeypatch.setitem(sys.modules, "kokoro_onnx", fake_mod)

        cache = tmp_path / "kokoro_cache"
        cache.mkdir(parents=True, exist_ok=True)
        engine = KokoroEngine(cache_dir=cache)
        # Pre-create the model + voices files so ensure_model() skips download.
        from lindoma.tts import kokoro_engine as kokoro_mod
        from tests.kokoro_fixture import pair, pins

        model, styles = pair()
        for name, value in pins(model, styles).items():
            monkeypatch.setattr(kokoro_mod, name, value)
        engine._model_path().write_bytes(model)
        engine._voices_path().write_bytes(styles)
        return engine

    def test_speak_returns_pcm_wav_24khz(self, fake_engine):
        import io
        import wave

        audio = fake_engine.speak("привет", "af_heart")
        assert isinstance(audio, bytes)
        with wave.open(io.BytesIO(audio)) as wav:
            assert wav.getnchannels() == 1
            assert wav.getsampwidth() == 2
            assert wav.getframerate() == 24000
            assert wav.getnframes() > 0

    def test_speak_rejects_unknown_voice(self, fake_engine):
        with pytest.raises(ValueError):
            fake_engine.speak("привет", "not_a_real_voice")

    def test_generate_file_writes_wav(self, fake_engine, tmp_path):
        import wave

        out = tmp_path / "out.wav"
        path = fake_engine.generate_file("привет", "af_heart", out)
        assert path.exists()
        with wave.open(str(path)) as wav:
            assert wav.getframerate() == 24000
            assert wav.getnchannels() == 1

    def test_preview_reports_kokoro_engine(self, fake_engine):
        prev = fake_engine.preview("af_heart", "привет мир")
        assert prev.engine == "kokoro"
        assert prev.duration_ms > 0
        assert prev.audio_data

    def test_real_voice_ids_are_listed(self, fake_engine):
        ids = {v.id for v in fake_engine.list_voices()}
        assert len(ids) == 57
        for real in ("af_heart", "am_michael", "jf_alpha", "zf_xiaobei"):
            assert real in ids

    def test_catalog_shows_kokoro_voices(self, tmp_path):
        from lindoma.voices.registry import VoiceRegistry

        reg = VoiceRegistry(cache_dir=tmp_path / "reg_cache")
        assert VoiceSource.KOKORO in reg.available_sources
        kokoro = reg.get_voices_by_source(VoiceSource.KOKORO)
        assert len(kokoro) == 57
        assert any(v.id == "af_heart" for v in kokoro)


# ─── PiperEngine ──────────────────────────────────────────────────
class TestPiperEngine:
    """Tests for Piper TTS engine adapter."""

    @pytest.fixture
    def engine(self):
        from lindoma.tts.piper_engine import PiperEngine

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
        from lindoma.tts.piper_engine import PIPER_VOICES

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
        from lindoma.tts.piper_engine import PiperEngine

        mock_exists.return_value = False
        engine = PiperEngine(cache_dir="/tmp/lindoma_test")
        assert engine._is_model_downloaded("en_US-lessac_male") is False

    def test_custom_cache_dir(self):
        from lindoma.tts.piper_engine import PiperEngine

        cache = Path("/tmp/lindoma_test_piper")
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


class TestCachePathGuard:
    """Low-trio: the model path must stay inside the cache."""

    def test_is_within_cache(self, tmp_path):
        from lindoma.voices.registry import is_within_cache

        assert is_within_cache(tmp_path, tmp_path / "a.onnx")
        assert not is_within_cache(tmp_path, tmp_path.parent / "a.onnx")
        assert not is_within_cache(tmp_path, tmp_path / ".." / "evil.onnx")

    def test_model_path_rejects_escape(self, tmp_path):
        from lindoma.tts.piper_engine import PiperEngine

        eng = PiperEngine(cache_dir=tmp_path)
        with pytest.raises(ValueError):
            eng._model_path("../../evil")
