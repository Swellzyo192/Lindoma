"""Small, voice-specific catalog recordings. Never downloads or loads a model.

Only entries in the packaged manifest can select an origin or digest. Remote
audio is fetched after an explicit preview click; opening the catalog is offline.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import tempfile
import wave
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit

from lindoma.core.model_transport import PIPER_ORIGINS, checked_cache_path, stream_artifact

MAX_BYTES = 2 * 1024 * 1024
MAX_SECONDS = 12
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_ALLOWED = PIPER_ORIGINS | frozenset({"cdn-uploads.huggingface.co"})


@dataclass(frozen=True)
class Demo:
    mode: str
    sha256: str
    size: int
    source: str
    asset: str = ""


@lru_cache(maxsize=1)
def _index() -> dict[tuple[str, str], Demo]:
    result = {}
    try:
        index = json.loads(files("lindoma.voices").joinpath("demos.json").read_text("utf-8"))
        for row in index["recordings"]:
            voice, engine = row["voice_id"], row["engine"]
            mode, digest, size = row["mode"], row["sha256"], row["bytes"]
            if not (
                _SAFE_ID.fullmatch(voice)
                and engine in {"kokoro", "piper", "silero"}
                and _DIGEST.fullmatch(digest)
                and type(size) is int
                and 44 <= size <= MAX_BYTES
            ):
                continue
            url = row["source"]
            if mode == "bundled":
                asset = row["asset"]
                if asset != voice + ".wav":
                    continue
            elif mode == "remote":
                p = urlsplit(url)
                if p.scheme != "https" or p.hostname not in _ALLOWED:
                    continue
                asset = ""
            else:
                continue
            result[engine, voice] = Demo(mode, digest, size, url, asset)
    except (OSError, KeyError, TypeError, ValueError):
        return {}
    return result


def lookup(engine: str, voice_id: str) -> Demo | None:
    return _index().get((engine, voice_id))


def _verified(data: bytes, demo: Demo) -> bool:
    return len(data) == demo.size and hashlib.sha256(data).hexdigest() == demo.sha256


def _check(event):
    if event is not None and event.is_set():
        raise InterruptedError("Прослушивание остановлено")


def _pcm(data: bytes) -> bytes:
    """Decode bounded blocks, not an untrusted entire compressed stream."""
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(io.BytesIO(data)) as src:
        rate, channels = src.samplerate, src.channels
        if not (
            8000 <= rate <= 48000
            and channels in (1, 2)
            and src.format in ("WAV", "WAVEX", "MP3", "MPEG")
            and src.frames > 0
        ):
            raise ValueError("Неподдерживаемый формат демозаписи")
        arr = src.read(min(src.frames, MAX_SECONDS * rate), dtype="int16", always_2d=True)
        if not len(arr):
            raise ValueError("Демозапись пуста")
        if src.frames > len(arr):
            n = min(len(arr), rate // 32)
            arr[-n:] = (arr[-n:] * np.linspace(1.0, 0.0, n)[:, None]).astype("int16")
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        w.writeframes(arr.astype("<i2", copy=False).tobytes())
    return out.getvalue()


def read_demo(demo: Demo, cache_dir: Path, cancel=None) -> bytes:
    _check(cancel)
    if demo.mode == "bundled":
        with files("lindoma.voices").joinpath("demos", demo.asset).open("rb") as f:
            data = f.read(MAX_BYTES + 1)
        if not _verified(data, demo):
            raise ValueError("Встроенная демозапись повреждена")
        return data  # PCM WAV, normalized and verified during packaging.
    cache_dir = Path(cache_dir)
    destination = checked_cache_path(cache_dir, "demo-" + demo.sha256 + ".audio")
    if destination.is_file() and destination.stat().st_size == demo.size:
        with destination.open("rb") as f:
            data = f.read(MAX_BYTES + 1)
        if _verified(data, demo):
            return _pcm(data)
    cache_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".demo-", dir=cache_dir) as stage:
        part = Path(stage) / "download"
        stream_artifact(
            demo.source,
            part,
            origins=_ALLOWED,
            max_bytes=MAX_BYTES,
            expected_size=demo.size,
            expected_sha256=demo.sha256,
            check_cancelled=lambda: _check(cancel),
        )
        data = part.read_bytes()
        audio = _pcm(data)
        _check(cancel)
        checked_cache_path(cache_dir, destination.name)
        part.replace(destination)
        return audio
