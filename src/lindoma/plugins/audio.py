"""Approved, data-only audio postprocessors. No entry-point discovery or model loading."""

from __future__ import annotations

import asyncio
import logging
import re
import struct
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from types import MappingProxyType

from lindoma.core.privacy import offline_enabled
from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import current

_MAX = 16 * 1024 * 1024
_SECONDS = 60
_TIMEOUT = 15.0
_SLOT = threading.Lock()
_KEY = "rvc_audio_plugin"
log = logging.getLogger(__name__)


class PluginError(ValueError):
    """Stable error code, safe for diagnostics; never includes server responses."""


class PluginCancelled(PluginError):
    pass


@dataclass(frozen=True)
class AudioPluginSettings:
    enabled: bool = False
    live_enabled: bool = False
    host: str = "127.0.0.1"
    port: int = 8000
    model_id: str = ""
    fallback_original: bool = False


@dataclass(frozen=True)
class AudioPluginInfo:
    plugin_id: str
    api_version: int
    input_format: str
    output_format: str


AUDIO_PLUGINS = MappingProxyType(
    {"rvc": AudioPluginInfo("rvc", 1, "audio/wav; PCM16 mono", "audio/wav; PCM16 mono")}
)


def _validate(s):
    if (
        type(s) is not AudioPluginSettings
        or any(type(v) is not bool for v in (s.enabled, s.live_enabled, s.fallback_original))
        or type(s.host) is not str
        or s.host not in ("127.0.0.1", "::1")
        or type(s.port) is not int
        or not 1 <= s.port <= 65535
        or type(s.model_id) is not str
        or ((s.model_id or s.enabled) and not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", s.model_id))
    ):
        raise PluginError("rvc_invalid_settings")
    return s


def read_plugin_settings() -> AudioPluginSettings:
    raw = read_settings(current().settings_file).get(_KEY, {})
    if not isinstance(raw, dict):
        raise PluginError("rvc_invalid_settings")
    try:
        return _validate(AudioPluginSettings(**raw))
    except TypeError:
        raise PluginError("rvc_invalid_settings") from None


def save_plugin_settings(settings: AudioPluginSettings) -> None:
    value = asdict(_validate(settings))
    update_settings(current().settings_file, lambda data: data.update({_KEY: value}))


def _check(event):
    if event is not None and event.is_set():
        raise PluginCancelled("rvc_cancelled")


def _pcm(blob):
    """Validate the entire RIFF container, then return a metadata-free mono WAV."""
    if (
        type(blob) is not bytes
        or not 44 <= len(blob) <= _MAX
        or blob[:4] != b"RIFF"
        or blob[8:12] != b"WAVE"
        or int.from_bytes(blob[4:8], "little") + 8 != len(blob)
    ):
        raise PluginError("rvc_invalid_wav")
    pos, fmt, data = 12, None, None
    chunks = 0
    while pos < len(blob):
        if pos + 8 > len(blob) or chunks >= 128:
            raise PluginError("rvc_invalid_wav")
        chunks += 1
        tag, size = struct.unpack_from("<4sI", blob, pos)
        pos += 8
        end = pos + size
        if end + (size & 1) > len(blob):
            raise PluginError("rvc_invalid_wav")
        if tag == b"fmt ":
            if (
                fmt is not None
                or size not in (16, 18)
                or (size == 18 and blob[pos + 16 : end] != b"\0\0")
            ):
                raise PluginError("rvc_invalid_wav")
            fmt = struct.unpack_from("<HHIIHH", blob, pos)
        elif tag == b"data":
            if data is not None or fmt is None:
                raise PluginError("rvc_invalid_wav")
            data = memoryview(blob)[pos:end]
        pos = end + (size & 1)
    if fmt is None or data is None or len(data) == 0:
        raise PluginError("rvc_invalid_wav")
    kind, channels, hz, byte_rate, align, bits = fmt
    if (
        kind != 1
        or channels != 1
        or not 8000 <= hz <= 96000
        or bits != 16
        or align != 2
        or byte_rate != hz * 2
        or len(data) % 2
        or len(data) > hz * 2 * _SECONDS
    ):
        raise PluginError("rvc_invalid_wav")
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        len(data) + 36,
        b"WAVE",
        b"fmt ",
        16,
        *fmt,
        b"data",
        len(data),
    )
    return header + data, len(data) / (2 * hz)


async def _convert(wav, s):
    import httpx

    host = "[::1]" if s.host == "::1" else "127.0.0.1"
    url = f"http://{host}:{s.port}/api/v1/convert"
    async with (
        httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=_TIMEOUT, http2=False
        ) as client,
        client.stream(
            "POST",
            url,
            headers={"Accept": "audio/wav", "Accept-Encoding": "identity"},
            # Upstream convert_upload declares scalar parameters as query parameters,
            # not FastAPI Form fields. Never include chat text or filesystem paths.
            params={
                "model_id": s.model_id,
                "pitch": "0",
                "index_rate": "0",
                "f0_method": "rmvpe",
                "output_format": "wav",
            },
            files={"audio": ("audio.wav", wav, "audio/wav")},
        ) as response,
    ):
        if response.status_code != 200:
            raise PluginError("rvc_service_error")
        if (
            response.headers.get("content-type", "").split(";")[0].strip().lower()
            not in {"audio/wav", "audio/wave", "audio/x-wav"}
            or response.headers.get("content-encoding", "identity").lower() != "identity"
        ):
            raise PluginError("rvc_invalid_response")
        length = response.headers.get("content-length")
        if length is not None and (
            not re.fullmatch("[0-9]{1,9}", length) or not 44 <= int(length) <= _MAX
        ):
            raise PluginError("rvc_invalid_response")
        buf = bytearray()
        async for chunk in response.aiter_raw(chunk_size=65536):
            if len(buf) + len(chunk) > _MAX:
                raise PluginError("rvc_invalid_response")
            buf.extend(chunk)
        if length is not None and len(buf) != int(length):
            raise PluginError("rvc_invalid_response")
        return bytes(buf)


async def _run(wav, s, cancel):
    _check(cancel)
    pending = asyncio.create_task(_convert(wav, s))
    try:
        deadline = asyncio.get_running_loop().time() + _TIMEOUT
        while True:
            _check(cancel)
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise PluginError("rvc_timeout")
            done, _ = await asyncio.wait({pending}, timeout=min(0.04, remaining))
            if done:
                _check(cancel)
                if asyncio.get_running_loop().time() >= deadline:
                    raise PluginError("rvc_timeout")
                return pending.result()
    finally:
        if not pending.done():
            pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


def process_audio(
    wav: bytes,
    *,
    scope: str = "test",
    cancel: threading.Event | None = None,
    settings: AudioPluginSettings | None = None,
    on_fallback: Callable[[str], None] | None = None,
) -> bytes:
    """Blocking worker-thread API. On opt-in fallback returns the exact original bytes."""
    _check(cancel)
    if scope not in ("test", "live"):
        raise PluginError("rvc_invalid_scope")
    s = _validate(settings) if settings is not None else read_plugin_settings()
    if not s.enabled or (scope == "live" and not s.live_enabled):
        return wav
    try:
        if offline_enabled():
            raise PluginError("rvc_offline")
        clean, duration = _pcm(wav)
        _check(cancel)
        if not _SLOT.acquire(blocking=False):
            raise PluginError("rvc_busy")
        try:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                pass
            else:
                raise PluginError("rvc_worker_required")
            try:
                result = asyncio.run(_run(clean, s, cancel))
            except PluginError:
                raise
            except Exception:
                raise PluginError("rvc_service_unavailable") from None
        finally:
            _SLOT.release()
        result, out_duration = _pcm(result)
        if not max(0.001, duration * 0.5 - 0.5) <= out_duration <= duration * 2 + 1:
            raise PluginError("rvc_invalid_duration")
        _check(cancel)
        return result
    except PluginCancelled:
        raise
    except PluginError as exc:
        _check(cancel)
        if not s.fallback_original:
            raise
        log.warning("RVC bypass: %s", exc)
        if on_fallback is not None:
            on_fallback(str(exc))
        _check(cancel)
        return wav
