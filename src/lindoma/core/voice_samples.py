"""Published recordings of voices, fetched when the user listens to one."""

from __future__ import annotations

import io
import tempfile
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from lindoma.core.model_transport import (
    PIPER_ORIGINS,
    checked_cache_path,
    matches_digest,
    stream_artifact,
)
from lindoma.core.voice_pins import VOICE_SAMPLES

if TYPE_CHECKING:
    from collections.abc import Callable


def has_sample(voice_id: str) -> bool:
    return voice_id in VOICE_SAMPLES


def _fetch(voice_id: str, directory: Path, check_cancelled: Callable[[], None]) -> Path:
    """Return the cached recording; download it when it is missing or damaged."""
    file = VOICE_SAMPLES[voice_id]
    path = checked_cache_path(directory, f"{voice_id}.sample{PurePosixPath(file.url).suffix}")
    if path.exists() and matches_digest(path, file.size, file.sha256):
        return path
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".sample-", dir=directory) as work:
        staged = Path(work) / path.name
        stream_artifact(
            file.url,
            staged,
            origins=PIPER_ORIGINS,
            expected_size=file.size,
            expected_sha256=file.sha256,
            check_cancelled=check_cancelled,
        )
        staged.replace(path)
    return path


def sample_wav(voice_id: str, directory: Path, check_cancelled: Callable[[], None]) -> bytes:
    """Return the recording as 16-bit WAV; the publishers use WAV and MP3."""
    import soundfile

    audio, sample_rate = soundfile.read(_fetch(voice_id, directory, check_cancelled), dtype="int16")
    wav = io.BytesIO()
    soundfile.write(wav, audio, sample_rate, format="WAV", subtype="PCM_16")
    return wav.getvalue()
