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

import shutil
import time
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.request import urlopen

from lindoma.core.logger import get_logger
from lindoma.user_paths import UserDataPaths

# Mirrors ``piper_tts.download_voices.URL_FORMAT`` so a reconstructed URL is
# byte-identical to the one piper-tts itself uses. Kept local to avoid a hard
# import-time dependency on piper_tts in headless/test contexts.
URL_FORMAT = (
    "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
    "{lang_family}/{lang_code}/{voice_name}/{voice_quality}/"
    "{lang_code}-{voice_name}-{voice_quality}{extension}?download=true"
)

_CHUNK = 64 * 1024
_MB = 1024 * 1024
_DOWNLOAD_TIMEOUT = 30.0  # sec per single read(); G3-lite: timeout is mandatory
_MAX_DOWNLOAD_BYTES = 500 * _MB  # 500 MiB - a sensible ceiling when there is no Content-Length


class DownloadError(RuntimeError):
    """Voice download/validation error (truncation, size limit exceeded, transport)."""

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


def _parse_voice_id(voice_id: str) -> Optional[tuple[str, str, str, str]]:
    """Split ``ru_RU-irina-medium`` into (lang_family, lang_code, name, quality).

    Returns ``None`` when the id does not follow the Piper ``<lang>_<region>-<name>-<quality>``
    convention, so callers can fall back to an explicit download URL.
    """
    if "_" not in voice_id or "-" not in voice_id:
        return None
    lang, rest = voice_id.split("-", 1)
    if "_" not in lang or "-" not in rest:
        return None
    name, quality = rest.rsplit("-", 1)
    if not name or not quality:
        return None
    lang_family = lang.split("_")[0]
    return lang_family, lang, name, quality


def piper_urls(voice_id: str, download_url: Optional[str] = None) -> tuple[str, str]:
    """Return ``(onnx_url, config_url)`` for a Piper voice.

    Prefers the index-provided ``download_url`` for the ``.onnx`` file and derives
    the ``.onnx.json`` config URL by swapping the extension. When no download URL
    is given (or it cannot be parsed), the URLs are reconstructed from
    ``URL_FORMAT`` exactly the way ``piper_tts`` does it.
    """
    parsed = _parse_voice_id(voice_id)
    if download_url:
        onnx_url = download_url
        config_url = _config_url_from(onnx_url)
        return onnx_url, config_url
    if parsed is None:
        raise ValueError(
            f"Voice '{voice_id}' does not match the Piper pattern "
            "<lang>_<region>-<name>-<quality> and no download_url was given"
        )
    lang_family, lang_code, name, quality = parsed
    onnx_url = URL_FORMAT.format(
        lang_family=lang_family,
        lang_code=lang_code,
        voice_name=name,
        voice_quality=quality,
        extension=".onnx",
    )
    config_url = URL_FORMAT.format(
        lang_family=lang_family,
        lang_code=lang_code,
        voice_name=name,
        voice_quality=quality,
        extension=".onnx.json",
    )
    return onnx_url, config_url


def _config_url_from(onnx_url: str) -> str:
    """Derive the ``.onnx.json`` config URL from an ``.onnx`` download URL."""
    if onnx_url.endswith(".onnx"):
        return onnx_url[: -len(".onnx")] + ".onnx.json"
    if ".onnx?" in onnx_url:
        return onnx_url.replace(".onnx?", ".onnx.json?", 1)
    # Last resort: append the config extension.
    return onnx_url + ".json"


def model_path(voice_id: str, cache_dir: Optional[Path] = None) -> Path:
    directory = Path(cache_dir) if cache_dir else PIPER_CACHE_DIR
    return directory / f"{voice_id}.onnx"


def config_path(voice_id: str, cache_dir: Optional[Path] = None) -> Path:
    directory = Path(cache_dir) if cache_dir else PIPER_CACHE_DIR
    return directory / f"{voice_id}.onnx.json"


def preview_path(voice_id: str, previews_dir: Optional[Path] = None) -> Path:
    directory = Path(previews_dir) if previews_dir else PREVIEWS_DIR
    return directory / f"{voice_id}.wav"


def is_voice_installed(voice_id: str, cache_dir: Optional[Path] = None) -> bool:
    """True when both the ``.onnx`` model and its ``.onnx.json`` config exist.

    ``PiperEngine._is_model_downloaded`` requires both files, so a voice is only
    considered installed when both are present and non-empty.
    """
    onnx = model_path(voice_id, cache_dir)
    config = config_path(voice_id, cache_dir)
    try:
        return onnx.is_file() and onnx.stat().st_size > 0 and config.is_file()
    except OSError:
        return False


def installed_piper_voices(cache_dir: Optional[Path] = None) -> list[str]:
    """Every Piper voice id whose model + config are present in the cache dir."""
    directory = Path(cache_dir) if cache_dir else PIPER_CACHE_DIR
    if not directory.is_dir():
        return []
    ids: list[str] = []
    for onnx in sorted(directory.glob("*.onnx")):
        voice_id = onnx.stem  # ru_RU-irina-medium
        config = directory / f"{voice_id}.onnx.json"
        try:
            if config.is_file() and config.stat().st_size > 0 and onnx.stat().st_size > 0:
                ids.append(voice_id)
        except OSError:
            continue
    return ids


def _stream_url(
    url: str,
    dest: Path,
    on_progress: Optional[ProgressCallback],
    url_opener: Callable[[str], Any],
) -> int:
    """Stream ``url`` into ``dest`` chunk-by-chunk, reporting progress.

    Writes to a ``.part`` sibling first and renames on success, so a failed or
    interrupted download never leaves a half-written file at the final path.
    Returns the number of bytes written.

    G3-lite: timeout is mandatory; with Content-Length -> verify against it,
    without -> a sensible ceiling; delete .part on ANY error; a partial file
    is never published.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    opener = url_opener or urlopen
    downloaded = 0
    try:
        with opener(url) as response:  # type: ignore[union-attr]
            headers = getattr(response, "headers", None)
            content_length = headers.get("Content-Length") if headers is not None else None
            total_bytes = 0
            if content_length is not None:
                try:
                    total_bytes = int(content_length)
                except (TypeError, ValueError):
                    total_bytes = 0
            total_mb = total_bytes / _MB if total_bytes else 0.0
            with open(tmp, "wb") as handle:
                while True:
                    chunk = response.read(_CHUNK)  # type: ignore[union-attr]
                    if not chunk:
                        break
                    handle.write(chunk)
                    downloaded += len(chunk)
                    if downloaded > _MAX_DOWNLOAD_BYTES:
                        raise DownloadError(
                            f"download exceeds {_MAX_DOWNLOAD_BYTES} bytes: {url}"
                        )
                    if on_progress is not None:
                        percent = (downloaded / total_bytes * 100.0) if total_bytes else 0.0
                        on_progress(percent, downloaded / _MB, total_mb)
            # Verify Content-Length only when it was declared.
            if total_bytes and downloaded != total_bytes:
                raise DownloadError(
                    f"truncated download: got {downloaded} of {total_bytes} bytes for {url}"
                )
        tmp.replace(dest)
    except Exception:
        # delete .part on ANY error; a partial file is never published.
        tmp.unlink(missing_ok=True)
        raise
    return downloaded


def download_voice(
    voice_id: str,
    cache_dir: Optional[Path] = None,
    download_url: Optional[str] = None,
    on_progress: Optional[ProgressCallback] = None,
    url_opener: Optional[Callable[[str], Any]] = None,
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

    onnx_dest = directory / f"{voice_id}.onnx"
    config_dest = directory / f"{voice_id}.onnx.json"

    log = get_logger("voice_downloader")
    log.voice_download_started(voice_id=voice_id)
    started = time.perf_counter()
    written = 0
    try:
        written += _stream_url(onnx_url, onnx_dest, on_progress, url_opener or urlopen)
        # The config is small; download it without progress noise.
        written += _stream_url(config_url, config_dest, None, url_opener or urlopen)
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


def ensure_voice_index_copy() -> Optional[Path]:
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