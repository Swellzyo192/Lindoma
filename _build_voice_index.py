"""Build the community voice index seed data (step B1).

Generates ``src/lindoma/voices/voice_index.json`` from:
- all 17 Piper voices in ``PIPER_VOICES`` (license Apache-2.0),
- local Kokoro and optional Silero speaker metadata (no model loading),
- all Edge voices from the real ``edge_tts.list_voices()`` (license MIT-like).

Every entry is validated against ``voice_index_schema.json`` (jsonschema) and
the pydantic ``VoiceMetadata`` model before the file is written.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from datetime import UTC, datetime, timezone
from pathlib import Path

import jsonschema

SRC = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SRC))

from lindoma.tts.piper_engine import PIPER_VOICES  # noqa: E402
from lindoma.voices.index import VoiceMetadata, validate_voice_metadata  # noqa: E402

VOICES_DIR = SRC / "lindoma" / "voices"
OUT = VOICES_DIR / "voice_index.json"
SCHEMA = VOICES_DIR / "voice_index_schema.json"

# rhasspy/piper-voices output sample rates by quality tier.
PIPER_SAMPLE_RATE = {"x_low": 16000, "low": 22050, "medium": 22050, "high": 32000}

# Same URL template piper_tts.download_voices uses to fetch a .onnx from HF.
HF_URL_FORMAT = (
    "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
    "{lang_family}/{lang_code}/{voice_name}/{voice_quality}/"
    "{lang_code}-{voice_name}-{voice_quality}{extension}?download=true"
)
VOICE_PATTERN = re.compile(
    r"^(?P<lang_family>[^-]+)_(?P<lang_region>[^-]+)-(?P<voice_name>[^-]+)-(?P<voice_quality>.+)$"
)

CREATED_AT = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def piper_entries() -> list[dict]:
    entries = []
    for vid, name, lang, lang_name, quality, gender, accent, size in PIPER_VOICES:
        m = VOICE_PATTERN.match(vid)
        assert m, f"voice_id does not match Piper pattern: {vid}"
        lang_family = m.group("lang_family")
        lang_code = lang_family + "_" + m.group("lang_region")
        voice_name = m.group("voice_name")
        voice_quality = m.group("voice_quality")
        download_url = HF_URL_FORMAT.format(
            lang_family=lang_family,
            lang_code=lang_code,
            voice_name=voice_name,
            voice_quality=voice_quality,
            extension=".onnx",
        )
        quality_str = quality.value  # "medium" | "high"
        gender_str = gender.value  # "female" | "male"
        tags = ["piper", "local", lang, quality_str, gender_str]
        if accent:
            tags.append(accent)
        entries.append(
            {
                "voice_id": vid,
                "engine": "piper",
                "language": lang,
                "gender": gender_str,
                "quality": quality_str,
                "sample_rate": PIPER_SAMPLE_RATE.get(quality_str, 22050),
                "license": "Apache-2.0",
                "preview_url": None,
                "download_url": download_url,
                "download_size_mb": float(size),
                "tags": tags,
                "created_at": CREATED_AT,
            }
        )
    return entries


def _edge_sample_rate(codec: str) -> int:
    """'audio-24khz-48kbitrate-mono-mp3' -> 24000."""
    m = re.search(r"audio-(\d+)khz", codec)
    return int(m.group(1)) * 1000 if m else 24000


# Real edge_tts.list_voices() output captured earlier (315 voices). The network
# is flaky from this host, so the generator reads this dump instead of refetching;
# it is byte-for-byte the real list_voices() payload.
EDGE_DUMP = Path(__file__).resolve().parent / "edge_voices_raw.json"


async def edge_entries() -> list[dict]:
    voices = json.loads(EDGE_DUMP.read_text(encoding="utf-8"))
    entries = []
    for v in voices:
        locale = v["Locale"]  # e.g. "af-ZA"
        lang = locale.split("-")[0].lower()  # ISO 639-1 language code
        gender = v["Gender"].lower()  # "female" | "male"
        tags = ["edge", "cloud", lang, gender, "neural"]
        for personality in v.get("VoiceTag", {}).get("VoicePersonalities", []):
            tags.append(personality.lower())
        entries.append(
            {
                "voice_id": v["ShortName"],
                "engine": "edge",
                "language": lang,
                "gender": gender,
                "quality": "high",
                "sample_rate": _edge_sample_rate(v.get("SuggestedCodec", "")),
                "license": "MIT-like",
                "preview_url": None,
                "download_url": None,
                "download_size_mb": 0.0,
                "tags": tags,
                "created_at": CREATED_AT,
            }
        )
    return entries


async def main() -> None:
    piper = piper_entries()
    edge = await edge_entries()
    from lindoma.core.voice_pins import KOKORO_RU_STYLES, KOKORO_STYLES
    from lindoma.tts.kokoro_engine import KOKORO_VOICES
    from lindoma.tts.silero_cis import SILERO_CIS_VOICES
    from lindoma.tts.silero_worker import SPEAKERS

    local = [
        dict(
            voice_id=v.id,
            engine="kokoro",
            language=v.language,
            gender=v.gender.value,
            quality="high",
            sample_rate=24000,
            license="Apache-2.0",
            preview_url=None,
            download_url=KOKORO_STYLES.url,
            download_size_mb=0.0,
            tags=["kokoro", "local", v.language, "high", v.gender.value],
            created_at=CREATED_AT,
        )
        for v in KOKORO_VOICES
    ]
    local.extend(
        {
            "voice_id": voice_id,
            "engine": "kokoro_ru",
            "language": "ru",
            "gender": "male" if voice_id == "kokoro_ru_dima" else "female",
            "quality": "high",
            "sample_rate": 24000,
            "license": "OpenRAIL",
            "preview_url": None,
            "download_url": None,
            "download_size_mb": 0.0,
            "tags": ["kokoro", "local", "ru", "optional", "shared-model"],
            "created_at": CREATED_AT,
        }
        for voice_id in KOKORO_RU_STYLES
    )
    local.extend(
        dict(
            voice_id=f"silero_ru_{s}",
            engine="silero",
            language="ru",
            gender="male" if s in ("aidar", "eugene") else "female",
            quality="high",
            sample_rate=24000,
            license="CC-BY-NC-SA-4.0",
            preview_url=None,
            download_url=None,
            download_size_mb=0.0,
            tags=["silero", "local", "ru", "optional", "shared-model"],
            created_at=CREATED_AT,
        )
        for s in SPEAKERS
    )
    local.extend(
        {
            "voice_id": voice.id,
            "engine": "silero_cis",
            "language": voice.language,
            "gender": voice.gender,
            "quality": "high",
            "sample_rate": 24000,
            "license": "MIT",
            "preview_url": None,
            "download_url": None,
            "download_size_mb": 0.0,
            "tags": ["silero", "local", voice.language, "optional", "shared-model"],
            "created_at": CREATED_AT,
        }
        for voice in SILERO_CIS_VOICES
    )
    all_voices = piper + edge + local
    print(f"PIPER={len(piper)} EDGE={len(edge)} OTHER_LOCAL={len(local)} TOTAL={len(all_voices)}")

    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    for entry in all_voices:
        jsonschema.validate(entry, schema)
        assert validate_voice_metadata(entry), f"pydantic rejected: {entry['voice_id']}"
        VoiceMetadata.model_validate(entry)

    OUT.write_text(json.dumps(all_voices, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"WROTE={OUT.resolve()}")


asyncio.run(main())
