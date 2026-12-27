"""Community Voice Index - JSON schema + Python API for reading it (step B1).

The index lives next to this module as ``voice_index.json`` (a JSON array of
voice entries) and is described by ``voice_index_schema.json``. This module
exposes the read-only API required by the B1 spec:

* :func:`load_voice_index` - load and validate the committed seed data.
* :func:`validate_voice_metadata` - pydantic-backed dict validation.
* :func:`filter_voices` - filter by engine / language / quality.
* :func:`get_voice` - lookup a single voice by ``voice_id``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

VOICES_DIR = Path(__file__).resolve().parent
INDEX_PATH = VOICES_DIR / "voice_index.json"
SCHEMA_PATH = VOICES_DIR / "voice_index_schema.json"


class VoiceMetadata(BaseModel):
    """One voice entry from the community voice index.

    Mirrors ``voice_index_schema.json`` field-for-field so that a dict which
    passes :func:`validate_voice_metadata` also satisfies the JSON schema.
    """

    model_config = ConfigDict(extra="forbid")

    voice_id: str = Field(min_length=1)
    engine: Literal["piper", "edge", "kokoro", "kokoro_ru", "silero", "silero_cis"]
    language: str = Field(pattern=r"^[a-z]{2,3}$")
    gender: Literal["male", "female", "neutral"]
    quality: Literal["low", "medium", "high"]
    sample_rate: int = Field(gt=0)
    license: str = Field(min_length=1)
    preview_url: str | None = None
    download_url: str | None = None
    download_size_mb: float = Field(ge=0)
    tags: list[str] = Field(default_factory=list)
    created_at: str


def validate_voice_metadata(voice: dict) -> bool:
    """Return ``True`` if ``voice`` conforms to the community voice index schema.

    Validation is performed with the pydantic :class:`VoiceMetadata` model, so
    unknown fields, wrong types and out-of-enum values all make it return
    ``False`` instead of raising.
    """
    try:
        VoiceMetadata.model_validate(voice)
    except ValidationError:
        return False
    return True


def load_voice_index() -> list[VoiceMetadata]:
    """Load the committed voice index seed data as validated :class:`VoiceMetadata`.

    Reads ``voice_index.json`` from this package's directory and validates every
    entry. Raises ``pydantic.ValidationError`` if any entry is malformed.
    """
    raw = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    return [VoiceMetadata.model_validate(entry) for entry in raw]


def filter_voices(
    engine: str | None = None,
    language: str | None = None,
    quality: str | None = None,
) -> list[VoiceMetadata]:
    """Filter the voice index by engine, language and/or quality.

    Each non-``None`` argument narrows the result; passing none of them returns
    the full index.
    """
    voices = load_voice_index()
    if engine is not None:
        voices = [v for v in voices if v.engine == engine]
    if language is not None:
        voices = [v for v in voices if v.language == language]
    if quality is not None:
        voices = [v for v in voices if v.quality == quality]
    return voices


def get_voice(voice_id: str) -> VoiceMetadata | None:
    """Return the voice with ``voice_id``, or ``None`` if it is not in the index."""
    if not validate_voice_id(voice_id):
        return None
    for voice in load_voice_index():
        if voice.voice_id == voice_id:
            return voice
    return None


VOICE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def validate_voice_id(voice_id: str) -> bool:
    """Low-priority guard: voice ids are cache path segments, keep them tame."""
    return bool(voice_id) and bool(VOICE_ID_RE.match(voice_id))
