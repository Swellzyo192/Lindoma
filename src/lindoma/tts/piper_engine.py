"""Piper TTS engine adapter — local ONNX inference via the ``piper-tts`` library.

Voices are real entries from ``rhasspy/piper-voices`` on HuggingFace and are
downloaded on demand into the cache directory. Model files follow the layout
used by ``piper_tts.download_voices``: ``<cache_dir>/<voice_id>.onnx`` plus
``<cache_dir>/<voice_id>.onnx.json``.
"""

from __future__ import annotations

import io
import json
import threading
import wave
from pathlib import Path

from lindoma.hardware import onnx_backend as hw
from lindoma.tts._base_types import BaseEngine
from lindoma.user_paths import UserDataPaths
from lindoma.voices.model import (
    Voice,
    VoiceGender,
    VoicePreview,
    VoiceQuality,
    VoiceSource,
)

# Real Piper voices (rhasspy/piper-voices on HuggingFace, medium/high quality).
# voice_id is the canonical download name accepted by piper_tts.download_voices.
# download_size_mb - the real .onnx size (HTTP content-length from the HF API,
# measured 2026-12-06; MB = bytes / 1e6, one decimal place).
# Format: (voice_id, name, language, language_name, quality, gender, accent, download_size_mb)
PIPER_VOICES = [
    # Russian
    (
        "ru_RU-irina-medium",
        "Irina (female)",
        "ru",
        "Русский",
        VoiceQuality.MEDIUM,
        VoiceGender.FEMALE,
        None,
        63.2,
    ),
    (
        "ru_RU-denis-medium",
        "Denis (male)",
        "ru",
        "Русский",
        VoiceQuality.MEDIUM,
        VoiceGender.MALE,
        None,
        63.2,
    ),
    (
        "ru_RU-dmitri-medium",
        "Dmitri (male)",
        "ru",
        "Русский",
        VoiceQuality.MEDIUM,
        VoiceGender.MALE,
        None,
        63.2,
    ),
    # English
    (
        "en_US-lessac-medium",
        "Lessac (male)",
        "en",
        "English",
        VoiceQuality.MEDIUM,
        VoiceGender.MALE,
        "us",
        63.2,
    ),
    (
        "en_US-kathleen-medium",
        "Kathleen (female)",
        "en",
        "English",
        VoiceQuality.MEDIUM,
        VoiceGender.FEMALE,
        "us",
        63.2,
    ),
    (
        "en_GB-alba-medium",
        "Alba (female)",
        "en",
        "English",
        VoiceQuality.MEDIUM,
        VoiceGender.FEMALE,
        "gb",
        63.2,
    ),
    # German
    (
        "de_DE-thorsten-high",
        "Thorsten (male)",
        "de",
        "Deutsch",
        VoiceQuality.HIGH,
        VoiceGender.MALE,
        None,
        113.9,
    ),
    (
        "de_DE-kerstin-medium",
        "Kerstin (female)",
        "de",
        "Deutsch",
        VoiceQuality.MEDIUM,
        VoiceGender.FEMALE,
        None,
        63.2,
    ),
    (
        "de_DE-thorsten_emotional-medium",
        "Thorsten emotional (male)",
        "de",
        "Deutsch",
        VoiceQuality.MEDIUM,
        VoiceGender.MALE,
        None,
        76.7,
    ),
    # French
    (
        "fr_FR-siwis-medium",
        "Siwis (female)",
        "fr",
        "Français",
        VoiceQuality.MEDIUM,
        VoiceGender.FEMALE,
        None,
        63.2,
    ),
    (
        "fr_FR-tom-medium",
        "Tom (male)",
        "fr",
        "Français",
        VoiceQuality.MEDIUM,
        VoiceGender.MALE,
        None,
        63.5,
    ),
    # Spanish
    (
        "es_MX-claude-high",
        "Claude (male)",
        "es",
        "Español",
        VoiceQuality.HIGH,
        VoiceGender.MALE,
        "mx",
        63.1,
    ),
    # Italian
    (
        "it_IT-serena-medium",
        "Serena (female)",
        "it",
        "Italiano",
        VoiceQuality.MEDIUM,
        VoiceGender.FEMALE,
        None,
        63.5,
    ),
    (
        "it_IT-paola-medium",
        "Paola (female)",
        "it",
        "Italiano",
        VoiceQuality.MEDIUM,
        VoiceGender.FEMALE,
        None,
        63.2,
    ),
    # Dutch
    (
        "nl_BE-nathalie-medium",
        "Nathalie (female)",
        "nl",
        "Nederlands",
        VoiceQuality.MEDIUM,
        VoiceGender.FEMALE,
        None,
        63.2,
    ),
    # Portuguese (Brazil)
    (
        "pt_BR-cadu-medium",
        "Cadu (male)",
        "pt",
        "Português",
        VoiceQuality.MEDIUM,
        VoiceGender.MALE,
        "br",
        63.2,
    ),
    (
        "pt_BR-faber-medium",
        "Faber (male)",
        "pt",
        "Português",
        VoiceQuality.MEDIUM,
        VoiceGender.MALE,
        "br",
        63.2,
    ),
]


class PiperModelNotReady(FileNotFoundError):
    """Synthesis requires an explicitly installed, intact Piper model."""


class PiperEngine(BaseEngine):
    """Adapter for Piper TTS (local ONNX inference)."""

    def __init__(self, cache_dir: Path | str | None = None):
        self._cache_dir = Path(cache_dir) if cache_dir else self._default_cache()
        self._device_keys = {}
        self._loaded_voices: dict[str, object] = {}  # voice_id -> PiperVoice
        self._load_lock = threading.Lock()

    @property
    def id(self) -> str:
        return "piper"

    @property
    def name(self) -> str:
        return "Piper (local)"

    @property
    def is_cloud(self) -> bool:
        return False

    @property
    def cpu_impact(self) -> str:
        return "low"

    @property
    def ram_impact_mb(self) -> int:
        return 200

    def _default_cache(self) -> Path:
        """Default Piper cache dir (via the active user-data paths object)."""
        from lindoma.user_paths import current

        cache = current().piper_cache_dir
        cache.mkdir(parents=True, exist_ok=True)
        return cache

    def list_voices(self) -> list[Voice]:
        """List all known Piper voices."""
        voices = []
        for vid, name, lang, lang_name, quality, gender, accent, size in PIPER_VOICES:
            # Check if model is downloaded
            is_local = self._is_model_downloaded(vid)
            voices.append(
                Voice(
                    id=vid,
                    name=name,
                    source=VoiceSource.PIPER,
                    language=lang,
                    language_name=lang_name,
                    quality=quality,
                    gender=gender,
                    accent=accent,
                    is_local=is_local,
                    download_size_mb=size if not is_local else 0,
                    tags=[quality.value, gender.value],
                )
            )
        from lindoma.core.community_voices import records

        for vid, row in records(self._cache_dir, installed_only=True).items():
            if self._is_model_downloaded(vid):
                voices.append(
                    Voice(
                        id=vid,
                        name=row["name"],
                        source=VoiceSource.PIPER,
                        language=row["language"],
                        language_name=row["language"],
                        quality=VoiceQuality.STANDARD,
                        is_local=True,
                        tags=("Пользовательский",),
                    )
                )
        return voices

    # ------------------------------------------------------------------
    # Model cache / download
    # ------------------------------------------------------------------

    def _model_path(self, voice_id: str) -> Path:
        from lindoma.core.voice_downloader import model_path

        return model_path(voice_id, self._cache_dir)

    def _config_path(self, voice_id: str) -> Path:
        from lindoma.core.voice_downloader import config_path

        return config_path(voice_id, self._cache_dir)

    def _is_model_downloaded(self, voice_id: str) -> bool:
        from lindoma.core.voice_downloader import is_voice_installed

        return is_voice_installed(voice_id, self._cache_dir)

    def ensure_voice(self, voice_id: str) -> Path:
        """Download the voice model into the cache if missing; return model path.

        Routes through the shared hardened loader (``lindoma.core.voice_downloader``)
        so the chat path gets the same timeout / Content-Length / atomic-write
        guarantees as the catalog, instead of bypassing it via piper_tts. Files
        land as ``<voice_id>.onnx`` and ``<voice_id>.onnx.json`` inside
        ``self._cache_dir``.
        """
        from lindoma.core import voice_downloader as vd

        model_path = self._model_path(voice_id)
        if vd.is_voice_installed(voice_id, self._cache_dir):
            return model_path

        if voice_id.startswith("userpiper-"):
            raise PiperModelNotReady("Пользовательский голос не установлен или повреждён.")
        if voice_id not in vd.PINNED_VOICES and (
            model_path.exists() or self._config_path(voice_id).exists()
        ):
            raise PiperModelNotReady("Incomplete custom Piper pair; restore both files manually")
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        vd.download_voice(voice_id, cache_dir=self._cache_dir)
        self._loaded_voices.pop(voice_id, None)
        return model_path

    def _load_voice(self, voice_id: str):
        """Load (and memoize) a PiperVoice for the given voice_id.

        Thread-safe: the slow ONNX load runs under ``self._load_lock`` with a
        double-check, so concurrent callers share a single loaded model.
        """
        model_path = self._model_path(voice_id)
        config_path = self._config_path(voice_id)
        with self._load_lock:
            # Friend behavior: a well-formed local pair (non-empty model +
            # non-empty config) is loadable even when no pin is registered;
            # is_voice_installed() alone stays strict for the catalog.
            has_local_pair = (
                model_path.exists()
                and model_path.stat().st_size > 0
                and config_path.exists()
                and config_path.stat().st_size > 0
            )
            if not self._is_model_downloaded(voice_id) and not has_local_pair:
                raise PiperModelNotReady(
                    f"Piper model '{voice_id}' not found in {self._cache_dir}. "
                    f"Download it first via PiperEngine.ensure_voice('{voice_id}')."
                )

            voice = self._loaded_voices.get(voice_id)
            plan = hw.plan_for("piper")
            if voice is not None and self._device_keys.get(voice_id) == hw.key(plan):
                return voice

            # Do not delete the live pair merely because its backend failed
            # to initialize; the failure may be an unavailable local runtime.
            from piper_tts.config import PiperConfig
            from piper_tts.voice import PiperVoice

            with config_path.open("r", encoding="utf-8") as file:
                config = PiperConfig.from_dict(json.load(file))
            session = hw.create_session(str(model_path), plan)
            voice = PiperVoice(config=config, session=session)
            self._device_keys[voice_id] = hw.key(plan)
            self._loaded_voices[voice_id] = voice
            return voice

    # ------------------------------------------------------------------
    # Synthesis
    # ------------------------------------------------------------------

    def _synthesize_wav(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        """Run local inference and wrap the PCM output in a WAV container."""
        if speed <= 0:
            raise ValueError(f"speed must be positive, got {speed}")

        voice = self._load_voice(voice_id)
        from piper_tts.config import SynthesisConfig

        # Piper's length_scale is the inverse of speech speed:
        # speed=2.0 -> length_scale=0.5 (twice as fast).
        syn_config = SynthesisConfig(length_scale=1.0 / speed) if speed != 1.0 else None

        pcm = bytearray()
        sample_rate = sample_width = channels = None
        for chunk in voice.synthesize(text, syn_config):
            if sample_rate is None:
                sample_rate = chunk.sample_rate
                sample_width = chunk.sample_width
                channels = chunk.sample_channels
            pcm.extend(chunk.audio_int16_bytes)

        if sample_rate is None:  # empty input — still return a valid empty WAV
            sample_rate, sample_width, channels = 22050, 2, 1

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(channels)
            wav.setsampwidth(sample_width)
            wav.setframerate(sample_rate)
            wav.writeframes(bytes(pcm))
        return buf.getvalue()

    def speak(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        """Generate speech and return WAV bytes (16-bit PCM)."""
        return self._synthesize_wav(text, voice_id, speed)

    def generate_file(
        self,
        text: str,
        voice_id: str,
        output_path: Path | str,
        speed: float = 1.0,
    ) -> Path:
        """Generate speech to a WAV file."""
        audio = self._synthesize_wav(text, voice_id, speed)
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(audio)
        return output_path

    def preview(self, voice_id: str, sample_text: str) -> VoicePreview:
        """Generate a short preview."""
        audio = self.speak(sample_text[:30], voice_id)
        with wave.open(io.BytesIO(audio)) as wav:
            duration_ms = int(wav.getnframes() * 1000 / wav.getframerate())
        return VoicePreview(
            voice_id=voice_id,
            audio_data=audio,
            duration_ms=duration_ms,
            engine="piper",
        )
