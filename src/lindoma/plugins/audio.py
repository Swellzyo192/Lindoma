"""Approved, data-only audio postprocessors. No entry-point discovery or model loading."""
from __future__ import annotations

import asyncio
import logging
import json
from time import monotonic
import unicodedata
import re
import struct
import threading
from collections import OrderedDict
from collections.abc import Callable, Coroutine
from dataclasses import asdict, dataclass
from pathlib import PureWindowsPath
from types import MappingProxyType
from typing import TypeVar

from lindoma.core.privacy import offline_enabled
from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import current

_MAX = 16 * 1024 * 1024
_SECONDS = 60
_TIMEOUT = 15.0
_SLOT = threading.Lock()
_DISCOVERY_SLOT = threading.Lock()
_LIST_TIMEOUT = 3.0
_LIST_MAX = 1024 * 1024
_LIST_COUNT = 1000
_BREAKER_SECONDS = 30.0
_BREAKER_LOCK = threading.Lock()
_BREAKER_LIMIT = 32
_BREAKERS: OrderedDict[tuple[str, int, str], tuple[float, str]] = OrderedDict()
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


AUDIO_PLUGINS = MappingProxyType({
    "rvc": AudioPluginInfo("rvc", 1, "audio/wav; PCM16 mono", "audio/wav; PCM16 mono")
})


def _validate(s: object) -> AudioPluginSettings:
    if (type(s) is not AudioPluginSettings
        or any(type(v) is not bool for v in (s.enabled, s.live_enabled, s.fallback_original))
        or type(s.host) is not str or s.host not in ("127.0.0.1", "::1")
        or type(s.port) is not int or not 1 <= s.port <= 65535
        or type(s.model_id) is not str
        or (s.model_id or s.enabled) and not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", s.model_id)):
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


def _check(event: threading.Event | None) -> None:
    if event is not None and event.is_set():
        raise PluginCancelled("rvc_cancelled")


def _breaker_key(s: AudioPluginSettings) -> tuple[str, int, str]:
    return s.host, s.port, s.model_id


def _breaker_check(s: AudioPluginSettings) -> None:
    key = _breaker_key(s)
    with _BREAKER_LOCK:
        failure = _BREAKERS.get(key)
        if failure is not None:
            deadline, code = failure
            if monotonic() < deadline:
                raise PluginError(code)
            _BREAKERS.pop(key, None)


def _breaker_failed(s: AudioPluginSettings, code: str) -> None:
    if code not in {"rvc_service_unavailable", "rvc_timeout"}:
        return
    with _BREAKER_LOCK:
        key = _breaker_key(s)
        _BREAKERS[key] = (monotonic() + _BREAKER_SECONDS, code)
        _BREAKERS.move_to_end(key)
        while len(_BREAKERS) > _BREAKER_LIMIT:
            _BREAKERS.popitem(last=False)


@dataclass(frozen=True)
class RvcVoiceModel:
    """Safe display name and opaque model ID; no server filesystem paths."""

    model_id: str
    name: str


async def _list_request(host: str, port: int) -> list[RvcVoiceModel]:
    import httpx

    address = "[::1]" if host == "::1" else "127.0.0.1"
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False,
                                 timeout=_LIST_TIMEOUT, http2=False) as client:
        async with client.stream(
            "GET", f"http://{address}:{port}/api/v1/models",
            headers={"Accept": "application/json", "Accept-Encoding": "identity"},
        ) as response:
            if response.status_code != 200:
                raise PluginError("rvc_service_unavailable")
            if (response.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json"
                or response.headers.get("content-encoding", "identity").lower() != "identity"):
                raise PluginError("rvc_invalid_response")
            length = response.headers.get("content-length")
            if length is not None and (not re.fullmatch("[0-9]{1,9}", length)
                                       or not 1 <= int(length) <= _LIST_MAX):
                raise PluginError("rvc_invalid_response")
            body = bytearray()
            async for chunk in response.aiter_raw(chunk_size=65536):
                if len(body) + len(chunk) > _LIST_MAX:
                    raise PluginError("rvc_invalid_response")
                body.extend(chunk)
            if length is not None and len(body) != int(length):
                raise PluginError("rvc_invalid_response")
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        raise PluginError("rvc_invalid_response") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list) or len(payload["models"]) > _LIST_COUNT:
        raise PluginError("rvc_invalid_response")
    models = {}
    for entry in payload["models"]:
        if not isinstance(entry, dict):
            continue
        model_id = entry.get("model_id")
        # Simple RVC API may use an integer identifier. Never coerce an
        # arbitrary object or path, even if its string representation fits.
        if type(model_id) is int and 0 <= model_id <= 2**63 - 1:
            model_id = str(model_id)
        if type(model_id) is not str or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", model_id):
            continue
        original = entry.get("loaded_model")
        if type(original) is str and 0 < len(original) <= 1024:
            name = PureWindowsPath(original.replace("/", "\\")).stem
            name = unicodedata.normalize("NFC", name)
            name = " ".join(name.split())
            if not name or any(unicodedata.category(c).startswith("C") or c in "<>" for c in name):
                name = model_id
        else:
            name = model_id
        models.setdefault(model_id, RvcVoiceModel(model_id, name[:64]))
    return list(models.values())


def list_models(host: str, port: int, *, cancel: threading.Event | None = None) -> list[RvcVoiceModel]:
    """Explicit, blocking discovery. Read-only; no settings or library writes."""
    _validate(AudioPluginSettings(host=host, port=port))
    _check(cancel)
    if offline_enabled():
        raise PluginError("rvc_offline")
    if not _DISCOVERY_SLOT.acquire(blocking=False):
        raise PluginError("rvc_busy")
    try:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise PluginError("rvc_worker_required")
        try:
            return asyncio.run(_await_bounded(_list_request(host, port), cancel, _LIST_TIMEOUT))
        except PluginError:
            raise
        except Exception as exc:
            import httpx
            code = "rvc_timeout" if isinstance(exc, httpx.TimeoutException) else "rvc_service_unavailable"
            raise PluginError(code) from None
    finally:
        _DISCOVERY_SLOT.release()


def _pcm(blob: object) -> tuple[bytes, float]:
    """Validate the entire RIFF container, then return a metadata-free mono WAV."""
    if (type(blob) is not bytes or not 44 <= len(blob) <= _MAX or blob[:4] != b"RIFF"
        or blob[8:12] != b"WAVE" or int.from_bytes(blob[4:8], "little") + 8 != len(blob)):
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
            if fmt is not None or size not in (16, 18) or (size == 18 and blob[pos+16:end] != b"\0\0"):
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
    if (kind != 1 or channels != 1 or not 8000 <= hz <= 96000 or bits != 16
        or align != 2 or byte_rate != hz * 2 or len(data) % 2 or len(data) > hz * 2 * _SECONDS):
        raise PluginError("rvc_invalid_wav")
    header = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", len(data)+36, b"WAVE", b"fmt ",
                         16, *fmt, b"data", len(data))
    return header + data, len(data) / (2 * hz)


async def _convert(wav: bytes, s: AudioPluginSettings) -> bytes:
    import httpx

    host = "[::1]" if s.host == "::1" else "127.0.0.1"
    url = f"http://{host}:{s.port}/api/v1/convert"
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False,
                                 timeout=_TIMEOUT, http2=False) as client:
        async with client.stream(
            "POST", url, headers={"Accept": "audio/wav", "Accept-Encoding": "identity"},
            # Upstream convert_upload declares scalar parameters as query parameters,
            # not FastAPI Form fields. Never include chat text or filesystem paths.
            params={"model_id": s.model_id, "pitch": "0", "index_rate": "0",
                  "f0_method": "rmvpe", "output_format": "wav"},
            files={"audio": ("audio.wav", wav, "audio/wav")},
        ) as response:
            if 500 <= response.status_code <= 599:
                raise PluginError("rvc_service_unavailable")
            if response.status_code != 200:
                raise PluginError("rvc_service_error")
            if (response.headers.get("content-type", "").split(";")[0].strip().lower()
                not in {"audio/wav", "audio/wave", "audio/x-wav"}
                or response.headers.get("content-encoding", "identity").lower() != "identity"):
                raise PluginError("rvc_invalid_response")
            length = response.headers.get("content-length")
            if length is not None and (not re.fullmatch("[0-9]{1,9}", length)
                                       or not 44 <= int(length) <= _MAX):
                raise PluginError("rvc_invalid_response")
            buf = bytearray()
            async for chunk in response.aiter_raw(chunk_size=65536):
                if len(buf) + len(chunk) > _MAX:
                    raise PluginError("rvc_invalid_response")
                buf.extend(chunk)
            if length is not None and len(buf) != int(length):
                raise PluginError("rvc_invalid_response")
            return bytes(buf)


_T = TypeVar("_T")


async def _await_bounded(coro: Coroutine[object, object, _T],
                         cancel: threading.Event | None, timeout: float) -> _T:
    pending = asyncio.create_task(coro)
    try:
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            _check(cancel)
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise PluginError("rvc_timeout")
            done, _ = await asyncio.wait({pending}, timeout=min(.04, remaining))
            if done:
                _check(cancel)
                if asyncio.get_running_loop().time() >= deadline:
                    raise PluginError("rvc_timeout")
                return pending.result()
    finally:
        if not pending.done():
            pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


async def _run(wav: bytes, s: AudioPluginSettings, cancel: threading.Event | None) -> bytes:
    try:
        return await _await_bounded(_convert(wav, s), cancel, _TIMEOUT)
    except PluginError:
        raise
    except Exception as exc:
        import httpx
        if isinstance(exc, httpx.TimeoutException):
            raise PluginError("rvc_timeout") from None
        raise


def process_audio(wav: bytes, *, scope: str = "test", cancel: threading.Event | None = None,
                  settings: AudioPluginSettings | None = None,
                  on_fallback: Callable[[str], None] | None = None) -> bytes:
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
            _breaker_check(s)
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                pass
            else:
                raise PluginError("rvc_worker_required")
            try:
                result = asyncio.run(_run(clean, s, cancel))
            except PluginError as exc:
                _breaker_failed(s, str(exc))
                raise
            except Exception:
                _breaker_failed(s, "rvc_service_unavailable")
                raise PluginError("rvc_service_unavailable") from None
        finally:
            _SLOT.release()
        result, out_duration = _pcm(result)
        if not max(.001, duration * .5 - .5) <= out_duration <= duration * 2 + 1:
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
