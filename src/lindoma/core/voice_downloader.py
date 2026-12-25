"""Piper voice download with progress reporting (step 8 - voice catalog).

The catalog needs to fetch a Piper ``.onnx`` model (plus its ``.onnx.json``
config) and show a real progress bar. ``piper_tts.download_voices.download_voice``
cannot drive a progress bar: it streams into a ``TemporaryDirectory`` and then
``replace()``s the files into place, so the destination path never sees partial
bytes. This module re-implements the same transfer - same HuggingFace source
(``rhasspy/piper-voices``), same URL layout, same on-disk result
(``{voice_id}.onnx`` + ``{voice_id}.onnx.json``) that ``PiperEngine`` reads -
but writes chunk-by-chunk to the final location so a callback can report
percent + megabytes as the bytes arrive.

Storage layout (matches ``PiperEngine._default_cache()`` and the task spec):

- models:  ``~/.cache/lindoma/piper/{voice_id}.onnx`` (+ ``.onnx.json``)
- previews: ``~/.cache/lindoma/previews/{voice_id}.wav``
- index copy: ``~/.config/lindoma/voice_index.json`` (seeded from the repo copy)
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from lindoma.core.logger import get_logger
from lindoma.core.model_transport import (
    MAX_MODEL_BYTES,
    PIPER_ORIGINS,
    DownloadError,
    checked_cache_path,
    publish_pair,
    stream_artifact,
)
from lindoma.core.piper_assets import PINNED_VOICES, PIPER_REVISION
from lindoma.user_paths import UserDataPaths

# Piper voice ids look like "<lang>_<LOCALE>-<name>-<quality>", e.g.
# "ru_RU-denis-medium". Used to distinguish real voice pairs from stray files.
_PIPER_ID_RE = re.compile(r"[a-z]{2,3}_[A-Z]{2}-.+")

URL_FORMAT = (
    "https://huggingface.co/rhasspy/piper-voices/resolve/{revision}/"
    "{lang_family}/{lang_code}/{voice_name}/{voice_quality}/"
    "{lang_code}-{voice_name}-{voice_quality}{extension}?download=true"
)
_PIPER_PATTERN = re.compile(
    r"(?P<family>[a-z]{2,3})_(?P<region>[A-Z]{2,3})-"
    r"(?P<name>[A-Za-z0-9][A-Za-z0-9_-]{0,70})-(?P<quality>x_low|low|medium|high)"
)
_MAX_DOWNLOAD_BYTES = MAX_MODEL_BYTES
_MAX_CONFIG_BYTES = 1024 * 1024

# --- canonical storage locations -------------------------------------------
# Profile-mode defaults resolved through the user-data paths object; portable
# mode re-points these module constants (see lindoma.cli).
_user_paths = UserDataPaths()
PIPER_CACHE_DIR = _user_paths.piper_cache_dir
PREVIEWS_DIR = _user_paths.previews_dir
CONFIG_DIR = _user_paths.config_dir
VOICE_INDEX_COPY = _user_paths.voice_index_file

# A progress callback receives (percent, downloaded_mb, total_mb).
ProgressCallback = Callable[[float, float, float], None]


def _parse_voice_id(voice_id: str) -> tuple[str, str, str, str] | None:
    """Split a canonical Piper identifier into safe URL path segments."""
    match = _PIPER_PATTERN.fullmatch(voice_id)
    if match is None:
        return None
    family, region, name, quality = match.groups()
    return family, f"{family}_{region}", name, quality


def piper_urls(voice_id: str, download_url: str | None = None) -> tuple[str, str]:
    """Build the pinned upstream URLs, never a caller-controlled download origin."""
    parsed = _parse_voice_id(voice_id)
    if parsed is None:
        raise ValueError(f"Invalid Piper voice identifier: {voice_id!r}")
    lang_family, lang_code, name, quality = parsed

    def canonical(extension: str, revision: str) -> str:
        return URL_FORMAT.format(
            revision=revision,
            lang_family=lang_family,
            lang_code=lang_code,
            voice_name=name,
            voice_quality=quality,
            extension=extension,
        )

    onnx_url = canonical(".onnx", PIPER_REVISION)
    # The shipped index has a legacy /main/ URL; use the pinned equivalent.
    # Do not silently allow other owners, paths or additional query parameters.
    if download_url not in (None, onnx_url, canonical(".onnx", "main")):
        raise ValueError("The Piper model must come from its canonical upstream path")
    return onnx_url, canonical(".onnx.json", PIPER_REVISION)


def _validate_cache_id(voice_id: str) -> None:
    # Preserve local custom models but reject anything beyond a single slug.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}", voice_id):
        raise ValueError(f"Invalid voice identifier: {voice_id!r}")


def model_path(voice_id: str, cache_dir: Path | None = None) -> Path:
    _validate_cache_id(voice_id)
    directory = Path(cache_dir) if cache_dir else PIPER_CACHE_DIR
    return checked_cache_path(directory, f"{voice_id}.onnx")


def config_path(voice_id: str, cache_dir: Path | None = None) -> Path:
    _validate_cache_id(voice_id)
    directory = Path(cache_dir) if cache_dir else PIPER_CACHE_DIR
    return checked_cache_path(directory, f"{voice_id}.onnx.json")


def preview_path(voice_id: str, previews_dir: Path | None = None) -> Path:
    _validate_cache_id(voice_id)
    directory = Path(previews_dir) if previews_dir else PREVIEWS_DIR
    return checked_cache_path(directory, f"{voice_id}.wav")


@lru_cache(maxsize=128)
def _digest_matches(path: Path, identity: tuple[int, ...], expected: str) -> bool:
    """Hash each distinct file version at most once in ordinary catalog scans."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


def _matches_pin(path: Path, size: int, digest: str) -> bool:
    info = path.stat()
    if info.st_size != size:
        return False
    identity = (info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_size)
    return _digest_matches(path, identity, digest)


def is_voice_installed(voice_id: str, cache_dir: Path | None = None) -> bool:
    """Check managed pairs against their pins, leaving custom local pairs alone."""
    try:
        onnx = model_path(voice_id, cache_dir)
        config = config_path(voice_id, cache_dir)
        pin = PINNED_VOICES.get(voice_id)
        if voice_id.casefold().startswith("userpiper-"):
            from lindoma.core.community_voices import installed_pin
            pin = installed_pin(onnx.parent, voice_id)
            if pin is None:
                return False
        if pin is not None:
            return (_matches_pin(config, pin[2], pin[3])
                    and _matches_pin(onnx, pin[0], pin[1]))
        # A well-formed *Piper-shaped* local pair (non-empty model, small
        # config) counts as installed, e.g. one published by download_voice
        # for an unpinned id. Randomly-named stray files ("v1.onnx") do not.
        if _PIPER_ID_RE.fullmatch(voice_id):
            return (onnx.stat().st_size > 0
                    and 0 < config.stat().st_size <= _MAX_CONFIG_BYTES)
        return False  # Unregistered legacy files are never implicitly trusted.
    except (OSError, ValueError):
        return False


def installed_piper_voices(cache_dir: Path | None = None) -> list[str]:
    """Every Piper voice id whose model + config are present in the cache dir."""
    directory = Path(cache_dir) if cache_dir else PIPER_CACHE_DIR
    if not directory.is_dir():
        return []
    return [
        onnx.stem
        for onnx in sorted(directory.glob("*.onnx"))
        if is_voice_installed(onnx.stem, directory)
    ]


def _validate_config(path: Path) -> None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        rate = data["audio"]["sample_rate"]
        if type(rate) is not int or not 1 <= rate <= 192000:
            raise ValueError("invalid sample rate")
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise DownloadError("Piper config has an invalid audio sample rate") from exc


def download_voice(
    voice_id: str,
    cache_dir: Path | None = None,
    download_url: str | None = None,
    on_progress: ProgressCallback | None = None,
    url_opener: Callable[[str], Any] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> Path:
    """Download a Piper voice (``.onnx`` + ``.onnx.json``) into the cache dir.

    ``on_progress(percent, downloaded_mb, total_mb)`` is invoked as bytes arrive
    for the model file (the config file is tiny and downloaded silently after
    it). Returns the path to the written ``.onnx`` model. Raises on transport
    failure; the final files are only present once both transfers succeed.
    """
    onnx_url, config_url = piper_urls(voice_id, download_url)
    directory = Path(cache_dir) if cache_dir else PIPER_CACHE_DIR
    directory.mkdir(parents=True, exist_ok=True)

    onnx_dest = model_path(voice_id, directory)
    config_dest = config_path(voice_id, directory)
    model_size, model_hash, config_size, config_hash = PINNED_VOICES.get(
        voice_id,
        (None, None, None, None),
    )
    log = get_logger("voice_downloader")
    log.voice_download_started(voice_id=voice_id)
    started = time.perf_counter()
    written = 0
    try:
        # Download both members into private staging before touching the visible pair.
        with tempfile.TemporaryDirectory(prefix=".voice-download-", dir=directory) as work:
            stage = Path(work)
            staged_model = stage / "model.onnx"
            staged_config = stage / "model.onnx.json"
            written += stream_artifact(
                onnx_url,
                staged_model,
                origins=PIPER_ORIGINS,
                max_bytes=_MAX_DOWNLOAD_BYTES,
                expected_size=model_size,
                expected_sha256=model_hash,
                on_progress=on_progress,
                url_opener=url_opener,
                check_cancelled=check_cancelled,
            )
            written += stream_artifact(
                config_url,
                staged_config,
                origins=PIPER_ORIGINS,
                max_bytes=_MAX_CONFIG_BYTES,
                expected_size=config_size,
                expected_sha256=config_hash,
                url_opener=url_opener,
                check_cancelled=check_cancelled,
            )
            _validate_config(staged_config)
            if check_cancelled is not None:
                check_cancelled()
            publish_pair(staged_config, staged_model, config_dest, onnx_dest)
    except Exception as exc:
        log.voice_download_failed(
            voice_id=voice_id, error_type=type(exc).__name__, bytes_written=written
        )
        raise
    log.voice_download_completed(
        voice_id=voice_id,
        bytes_written=written,
        duration_ms=(time.perf_counter() - started) * 1000.0,
    )
    return onnx_dest


def ensure_voice_index_copy() -> Path | None:
    """Seed ``~/.config/lindoma/voice_index.json`` from the bundled repo copy.

    The catalog reads the bundled index; this produces the user-facing copy the
    task spec asks for (``~/.config/…/voice_index.json``). Best-effort: returns
    the copy path on success, ``None`` when the bundled index is missing or the
    copy cannot be written.
    """
    try:
        from lindoma.voices.index import INDEX_PATH
    except Exception:  # pragma: no cover - index module always present
        return None
    if not INDEX_PATH.is_file():
        return None
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(INDEX_PATH, VOICE_INDEX_COPY)
    except OSError:
        return None
    return VOICE_INDEX_COPY
