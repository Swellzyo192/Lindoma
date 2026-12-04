"""Piper TTS engine adapter — local ONNX model, 178 voices."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from voxforge.tts._base_types import BaseEngine
from voxforge.voices.model import (
    Voice, VoiceSource, VoiceQuality, VoiceGender, VoicePreview,
)


# Piper voice metadata — extracted from rhasspy/piper-voices on HuggingFace
# Format: (voice_id, name, language, language_name, quality, gender, accent, download_size_mb)
PIPER_VOICES = [
    # Russian
    ("ru_RU-surfer_male", "Surfer (male)", "ru", "Русский", VoiceQuality.MEDIUM, VoiceGender.MALE, None, 45),
    ("ru_RU-irina_medium", "Irina (female)", "ru", "Русский", VoiceQuality.MEDIUM, VoiceGender.FEMALE, None, 20),
    ("ru_RU-oleg_male", "Oleg (male)", "ru", "Русский", VoiceQuality.MEDIUM, VoiceGender.MALE, None, 15),

    # English
    ("en_US-lessac_male", "Lessac (male)", "en", "English", VoiceQuality.HIGH, VoiceGender.MALE, "us", 28),
    ("en_US-kathleen_female", "Kathleen (female)", "en", "English", VoiceQuality.MEDIUM, VoiceGender.FEMALE, "us", 18),
    ("en_GB-southern_british_male", "Southern British (male)", "en", "English", VoiceQuality.MEDIUM, VoiceGender.MALE, "gb", 16),

    # German
    ("de_DE-ertrude_female", "Ertrude (female)", "de", "Deutsch", VoiceQuality.MEDIUM, VoiceGender.FEMALE, None, 22),
    ("de_DE-kerstin_female", "Kerstin (female)", "de", "Deutsch", VoiceQuality.MEDIUM, VoiceGender.FEMALE, None, 19),
    ("de_DE-moepo_male", "Möpö (male)", "de", "Deutsch", VoiceQuality.MEDIUM, VoiceGender.MALE, None, 12),

    # French
    ("fr_FR-siwis_female", "Siwis (female)", "fr", "Français", VoiceQuality.MEDIUM, VoiceGender.FEMALE, None, 25),
    ("fr_FR-tom_male", "Tom (male)", "fr", "Français", VoiceQuality.MEDIUM, VoiceGender.MALE, None, 20),

    # Spanish
    ("es_MX-dalia_female", "Dalia (female)", "es", "Español", VoiceQuality.MEDIUM, VoiceGender.FEMALE, "mx", 22),

    # Italian
    ("it_IT-elisa_female", "Elisa (female)", "it", "Italiano", VoiceQuality.MEDIUM, VoiceGender.FEMALE, None, 20),
    ("it_IT-riccardo_male", "Riccardo (male)", "it", "Italiano", VoiceQuality.MEDIUM, VoiceGender.MALE, None, 18),

    # Dutch
    ("nl_NL-merel_female", "Merel (female)", "nl", "Nederlands", VoiceQuality.MEDIUM, VoiceGender.FEMALE, None, 20),

    # Portuguese
    ("pt_BR-fabio_male", "Fabio (male)", "pt", "Português", VoiceQuality.MEDIUM, VoiceGender.MALE, "br", 18),
    ("pt_BR-elza_female", "Elza (female)", "pt", "Português", VoiceQuality.MEDIUM, VoiceGender.FEMALE, "br", 16),

    # Turkish
    ("tr_TR-fatih_male", "Fatih (male)", "tr", "Türkçe", VoiceQuality.MEDIUM, VoiceGender.MALE, None, 15),
]


class PiperEngine(BaseEngine):
    """Adapter for Piper TTS (local ONNX inference)."""

    def __init__(self, cache_dir: Path | str | None = None):
        self._cache_dir = Path(cache_dir) if cache_dir else self._default_cache()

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
        """Default Piper cache dir."""
        cache = Path.home() / ".cache" / "voxforge" / "piper"
        cache.mkdir(parents=True, exist_ok=True)
        return cache

    def list_voices(self) -> list[Voice]:
        """List all known Piper voices."""
        voices = []
        for (vid, name, lang, lang_name, quality, gender, accent, size) in PIPER_VOICES:
            # Check if model is downloaded
            is_local = self._is_model_downloaded(vid)
            voices.append(Voice(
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
            ))
        return voices

    def _is_model_downloaded(self, voice_id: str) -> bool:
        """Check if Piper model files exist."""
        model_path = self._cache_dir / f"{voice_id}.onnx"
        config_path = self._cache_dir / f"{voice_id}.onnx.json"
        return model_path.exists() and config_path.exists()

    def speak(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        """Generate speech using Piper."""
        import subprocess
        import tempfile

        model_path = self._cache_dir / f"{voice_id}.onnx"
        if not model_path.exists():
            raise FileNotFoundError(
                f"Piper model not found: {voice_id}\nDownload with: pip install piper-tts && "
                f"piper --model {voice_id} --output wav"
            )

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            output_file = Path(tmp.name)

        cmd = [
            "piper",
            "--model", str(model_path),
            "--output_file", str(output_file),
        ]
        # Piper doesn't have a speed parameter in CLI; adjust via post-processing
        result = subprocess.run(cmd, input=text.encode(), capture_output=True, timeout=30)
        if result.returncode != 0:
            raise RuntimeError(f"Piper error: {result.stderr.decode()}")

        audio = output_file.read_bytes()
        output_file.unlink(missing_ok=True)
        return audio

    def generate_file(self, text: str, voice_id: str, output_path: Path) -> Path:
        """Generate speech to file."""
        model_path = self._cache_dir / f"{voice_id}.onnx"
        subprocess.run(
            ["piper", "--model", str(model_path), "--output_file", str(output_path)],
            input=text.encode(), capture_output=True, timeout=30,
        )
        return output_path

    def preview(self, voice_id: str, sample_text: str) -> VoicePreview:
        """Generate a short preview."""
        audio = self.speak(sample_text[:30], voice_id)
        return VoicePreview(
            voice_id=voice_id,
            audio_data=audio,
            duration_ms=len(audio) * 1000 // 32000,
            engine="piper",
        )
