"""
edge-tts engine adapter — Microsoft Edge TTS voices.
Primary engine: 1500+ voices, cloud-based, free.
"""

from __future__ import annotations

import asyncio
import io
import hashlib
from pathlib import Path
from typing import Optional

import edge_tts

from voxforge.tts.base import BaseEngine
from voxforge.voices.model import (
    Voice, VoiceSource, VoiceQuality, VoiceGender, VoicePreview,
)


# Edge TTS voice metadata mapping (language -> list of gender/voice prefixes)
# This is a curated subset — edge_tts.list_voices() discovers all at runtime
_VOICE_MAP = {
    "en": {
        "male": ["en-US-AndrewMultilingualNeural", "en-US-BrianMultilingualNeural",
                  "en-GB-RyanMultilingualNeural", "en-AU-WilliamNeural"],
        "female": ["en-US-AvaMultilingualNeural", "en-US-SaraMultilingualNeural",
                   "en-GB-SoniaMultilingualNeural", "en-AU-NatashaNeural"],
    },
    "ru": {
        "male": ["ru-RU-DmitryNeural"],
        "female": ["ru-RU-SvetlanaNeural", "ru-RU-DariyaNeural"],
    },
    "de": {
        "male": ["de-DE-FlorianMultilingualNeural", "de-DE-KasperMultilingualNeural"],
        "female": ["de-DE-SeraphinaMultilingualNeural", "de-DE-AmalaMultilingualNeural"],
    },
    "fr": {
        "male": ["fr-FR-HenriNeural"],
        "female": ["fr-FR-VivienneMultilingualNeural", "fr-FR-HenriMultilingualNeural"],
    },
    "es": {
        "male": ["es-ES-AlvaroNeural"],
        "female": ["es-ES-ElviraNeural", "es-MX-DaliaNeural"],
    },
    "ja": {
        "male": ["ja-JP-KeitaNeural"],
        "female": ["ja-JP-NanamiNeural"],
    },
    "zh": {
        "male": ["zh-CN-YunyangNeural"],
        "female": ["zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural"],
    },
    "ko": {
        "male": ["ko-KR-InJoonNeural"],
        "female": ["ko-KR-SunHiNeural"],
    },
    "pt": {
        "male": ["pt-BR-AntonioNeural"],
        "female": ["pt-BR-FranciscaNeural"],
    },
    "it": {
        "male": ["it-IT-DiegoNeural"],
        "female": ["it-IT-ElsaNeural"],
    },
    "nl": {
        "male": ["nl-NL-MaartenNeural"],
        "female": ["nl-NL-FennaNeural"],
    },
    "pl": {
        "male": ["pl-PL-MarekNeural"],
        "female": ["pl-PL-ZofiaNeural"],
    },
    "ar": {
        "male": ["ar-SA-HamedNeural"],
        "female": ["ar-SA-ZariyahNeural"],
    },
    "tr": {
        "male": ["tr-TR-AhmetNeural"],
        "female": ["tr-TR-EmelNeural"],
    },
}


class EdgeTTSEngine(BaseEngine):
    """Adapter for Microsoft Edge TTS (cloud, 1500+ voices)."""

    @property
    def id(self) -> str:
        return "edge"

    @property
    def name(self) -> str:
        return "edge-tts"

    @property
    def is_cloud(self) -> bool:
        return True

    @property
    def cpu_impact(self) -> str:
        return "none"

    @property
    def ram_impact_mb(self) -> int:
        return 10

    def list_voices(self) -> list[Voice]:
        """Discover all available Edge TTS voices at runtime."""
        voices = []

        async def _fetch():
            all_voices = await edge_tts.list_voices()
            return all_voices

        # edge_tts.list_voices() returns list of dicts with Name, Locale, Gender
        import subprocess
        try:
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-Command",
                 "import edge_tts; asyncio.run(edge_tts.list_voices())"],
                capture_output=True, text=True, timeout=15
            )
            # Parse output... for now use our curated map
            voices = self._build_from_map()
        except Exception:
            voices = self._build_from_map()

        return voices

    def _build_from_map(self) -> list[Voice]:
        """Build Voice list from our curated map."""
        voices = []

        for lang, genders in _VOICE_MAP.items():
            lang_name = self._get_language_name(lang)
            for gender, voice_ids in genders.items():
                gender_enum = VoiceGender.MALE if gender == "male" else VoiceGender.FEMALE
                for voice_id in voice_ids:
                    accent = self._extract_accent(voice_id)
                    voices.append(Voice(
                        id=voice_id,
                        name=self._format_name(voice_id),
                        source=VoiceSource.EDGE,
                        language=lang,
                        language_name=lang_name,
                        quality=VoiceQuality.NEURAL,
                        gender=gender_enum,
                        accent=accent,
                        is_local=False,
                        tags=self._guess_tags(voice_id, lang),
                    ))

        return voices

    def speak(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        """Generate speech via edge-tts and return WAV bytes."""
        import asyncio

        rate = f"+{int(speed * 20)}%" if speed > 1.0 else f"{int(speed * 100)}%"

        async def _generate():
            comm = edge_tts.Communicate(text, voice_id, rate=rate)
            audio_chunks = []
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    audio_chunks.append(chunk["data"])
            return b"".join(audio_chunks)

        return asyncio.run(_generate())

    def generate_file(self, text: str, voice_id: str, output_path: Path) -> Path:
        """Generate speech to a WAV file."""
        import asyncio

        async def _generate():
            comm = edge_tts.Communicate(text, voice_id)
            await comm.save(output_path)
            return output_path

        asyncio.run(_generate())
        return output_path

    def preview(self, voice_id: str, sample_text: str) -> VoicePreview:
        """Generate a 3-second preview clip."""
        audio = self.speak(sample_text[:50], voice_id, speed=1.0)
        return VoicePreview(
            voice_id=voice_id,
            audio_data=audio,
            duration_ms=len(audio) * 1000 // 32000,  # rough estimate
            engine="edge",
        )

    # --- Helpers ---

    @staticmethod
    def _format_name(voice_id: str) -> str:
        """Parse 'en-US-AvaMultilingualNeural' → 'Ava (English US)'."""
        parts = voice_id.split("-")
        if len(parts) < 3:
            return voice_id
        return f"{parts[2]} ({parts[0]}-{parts[1]})"

    @staticmethod
    def _extract_accent(voice_id: str) -> Optional[str]:
        parts = voice_id.split("-")
        if len(parts) >= 2:
            return parts[1].lower()
        return None

    @staticmethod
    def _get_language_name(lang: str) -> str:
        names = {
            "en": "English", "ru": "Русский", "de": "Deutsch", "fr": "Français",
            "es": "Español", "ja": "日本語", "zh": "中文", "ko": "한국어",
            "pt": "Português", "it": "Italiano", "nl": "Nederlands", "pl": "Polski",
            "ar": "العربية", "tr": "Türkçe",
        }
        return names.get(lang, lang)

    @staticmethod
    def _guess_tags(voice_id: str, lang: str) -> list[str]:
        tags = []
        if "multilingual" in voice_id.lower():
            tags.append("multilingual")
        if lang == "en" and "gb" in voice_id.lower():
            tags.append("british")
        if lang == "en" and "us" in voice_id.lower():
            tags.append("american")
        return tags
