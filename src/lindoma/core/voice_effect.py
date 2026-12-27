"""Changes the voice of finished speech on a local RVC server, the Simple RVC API.

The server is a separate program. RVC models are pickle files that run code when they are
loaded, so only the server opens them.
"""

from __future__ import annotations

import asyncio
import io
import json
import time
import wave
from dataclasses import asdict, dataclass
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING, Any, NamedTuple, cast

from lindoma.core.bounded import StageStoppedError
from lindoma.core.logger import get_logger, monotonic_ms
from lindoma.core.privacy import offline_enabled
from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import current

if TYPE_CHECKING:
    from collections.abc import Callable

    import httpx

ADDRESS = "127.0.0.1"
MAX_PORT = 65535
CONVERT_TIMEOUT_S = 10.0
_LIST_TIMEOUT_S = 3.0
# Windows repeats a refused connection for two seconds.
_CONNECT_TIMEOUT_S = 1.0
# A silent server must not delay every message by the whole time limit.
_RETRY_AFTER_S = 30.0
_POLL_S = 0.02
_MAX_AUDIO = 16 * 1024 * 1024
_MAX_LIST = 1024 * 1024
_MAX_NAME = 100
_SAMPLE_RATES = range(8000, 96001)
_MAX_STRETCH = 2.0
_KEY = "voice_effect"
_HTTP_OK = 200
_HTTP_NOT_FOUND = 404

UNAVAILABLE = "effect_unavailable"
TIMEOUT = "effect_timeout"
NO_MODEL = "effect_no_model"
SERVER = "effect_server"
REPLY = "effect_reply"

OFFLINE = "effect_offline"

EFFECT_FAILURES: dict[str, tuple[str, str]] = {
    OFFLINE: (
        "Эффект RVC отключён в автономном режиме.",
        "RVC is disabled in offline mode.",
    ),
    UNAVAILABLE: (
        "Нет эффекта голоса: сервер RVC не отвечает. Запустите его и проверьте порт.",
        "No voice effect: the RVC server does not answer. Start it and check the port.",
    ),
    TIMEOUT: (
        "Нет эффекта голоса: сервер RVC не успел за 10 с. В первый раз он скачивает свои модели.",
        "No voice effect: the RVC server needs over 10 s. On the first run it downloads models.",
    ),
    NO_MODEL: (
        "Нет эффекта голоса: модель не загружена на сервере RVC. Загрузите её там снова.",
        "No voice effect: the model is not loaded on the RVC server. Load it there again.",
    ),
    SERVER: (
        "Нет эффекта голоса: ошибка на сервере RVC. Причина указана в его окне.",
        "No voice effect: an error on the RVC server. Its window shows the reason.",
    ),
    REPLY: (
        "Нет эффекта голоса: ответ не подходит. Проверьте, что на этом порту Simple RVC API.",
        "No voice effect: unusable reply. Check that Simple RVC API runs on this port.",
    ),
}

_log = get_logger("voice_effect")


class EffectError(RuntimeError):
    """The effect was not applied; ``code`` is a key of EFFECT_FAILURES."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(EFFECT_FAILURES[code][0])


class VoiceModel(NamedTuple):
    """A model that the server has loaded."""

    model_id: str
    name: str


@dataclass(frozen=True)
class EffectSettings:
    enabled: bool = False
    port: int = 8000
    model_id: str = ""
    model_name: str = ""


def load_effect_settings() -> EffectSettings:
    """Read the saved settings; malformed ones turn the effect off."""
    raw = read_settings(current().settings_file).get(_KEY)
    if not isinstance(raw, dict):
        return EffectSettings()
    saved = cast("dict[str, object]", raw)
    enabled, port = saved.get("enabled"), saved.get("port")
    model_id, name = saved.get("model_id"), saved.get("model_name")
    if (
        not isinstance(enabled, bool)
        or type(port) is not int
        or not 1 <= port <= MAX_PORT
        or not isinstance(model_id, str)
        or not isinstance(name, str)
    ):
        return EffectSettings()
    return EffectSettings(enabled and bool(model_id), port, model_id, name)


def save_effect_settings(settings: EffectSettings) -> None:
    def apply(data: dict[str, Any]) -> None:
        data[_KEY] = asdict(settings)

    update_settings(current().settings_file, apply)


def _never() -> bool:
    return False


async def _send(request: httpx.Request, limit: int) -> tuple[int, bytes]:
    import httpx

    timeout = httpx.Timeout(None, connect=_CONNECT_TIMEOUT_S)
    async with httpx.AsyncClient(
        trust_env=False, follow_redirects=False, timeout=timeout
    ) as client:
        response = await client.send(request, stream=True)
        body = bytearray()
        async for chunk in response.aiter_raw():
            body += chunk
            if len(body) > limit:
                raise EffectError(REPLY)
        return response.status_code, bytes(body)


async def _send_until(
    request: httpx.Request, limit: int, timeout_s: float, cancelled: Callable[[], bool]
) -> tuple[int, bytes]:
    task = asyncio.create_task(_send(request, limit))
    try:
        async with asyncio.timeout(timeout_s):
            while not task.done():
                if cancelled():
                    raise StageStoppedError
                await asyncio.wait({task}, timeout=_POLL_S)
        return task.result()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _fetch(
    request: httpx.Request, limit: int, timeout_s: float, cancelled: Callable[[], bool]
) -> tuple[int, bytes]:
    """Return the status and the body; the connection closes on a cancel or a time limit."""
    if offline_enabled():
        raise EffectError(OFFLINE)
    import httpx

    try:
        return asyncio.run(_send_until(request, limit, timeout_s, cancelled))
    except TimeoutError:
        raise EffectError(TIMEOUT) from None
    except httpx.HTTPError:
        raise EffectError(UNAVAILABLE) from None


def list_models(port: int) -> list[VoiceModel]:
    """Ask the server for its loaded models."""
    import httpx

    request = httpx.Request("GET", f"http://{ADDRESS}:{port}/api/v1/models")
    status, body = _fetch(request, _MAX_LIST, _LIST_TIMEOUT_S, _never)
    if status != _HTTP_OK:
        raise EffectError(REPLY)
    try:
        return [
            VoiceModel(
                str(model["model_id"]),
                # Accepts Windows and POSIX separators.
                PureWindowsPath(str(model["loaded_model"])).stem[:_MAX_NAME],
            )
            for model in json.loads(body)["models"]
        ]
    except (ValueError, KeyError, TypeError, RecursionError):
        raise EffectError(REPLY) from None


def _read_wav(data: bytes) -> tuple[bytes, int]:
    """Return the samples and the rate of a 16-bit mono clip."""
    try:
        with wave.open(io.BytesIO(data), "rb") as clip:
            layout = (clip.getnchannels(), clip.getsampwidth())
            rate, count = clip.getframerate(), clip.getnframes()
            samples = clip.readframes(count)
    except (EOFError, RuntimeError, wave.Error):  # a wrong chunk size is a RuntimeError
        raise EffectError(REPLY) from None
    if layout != (1, 2) or rate not in _SAMPLE_RATES or not 0 < len(samples) == count * 2:
        raise EffectError(REPLY)
    return samples, rate


def _write_wav(samples: bytes, rate: int) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as clip:
        clip.setnchannels(1)
        clip.setsampwidth(2)
        clip.setframerate(rate)
        clip.writeframes(samples)
    return output.getvalue()


def _convert(wav: bytes, settings: EffectSettings, cancelled: Callable[[], bool]) -> bytes:
    import httpx

    request = httpx.Request(
        "POST",
        f"http://{ADDRESS}:{settings.port}/api/v1/convert",
        params={
            "model_id": settings.model_id,
            "output_format": "wav",
            "f0_method": "rmvpe",
            "index_rate": "0",
        },
        files={"audio": ("speech.wav", wav, "audio/wav")},
        headers={"Accept-Encoding": "identity"},
    )
    status, body = _fetch(request, _MAX_AUDIO, CONVERT_TIMEOUT_S, cancelled)
    if status == _HTTP_NOT_FOUND:
        raise EffectError(NO_MODEL)
    if status != _HTTP_OK:
        raise EffectError(SERVER)
    source, source_rate = _read_wav(wav)
    samples, rate = _read_wav(body)
    stretch = (len(samples) / rate) / (len(source) / source_rate)
    if not 1 / _MAX_STRETCH <= stretch <= _MAX_STRETCH:
        raise EffectError(REPLY)
    return _write_wav(samples, rate)


def apply_effect(wav: bytes, cancelled: Callable[[], bool]) -> bytes:
    """Convert the speech, or return it as is when the effect is off. Blocks: use a thread."""
    settings = load_effect_settings()
    if not settings.enabled:
        return wav
    started = time.perf_counter()
    try:
        converted = _convert(wav, settings, cancelled)
    except EffectError as exc:
        _log.log("voice_effect_failed", level="error", error_type=exc.code)
        raise
    _log.log("voice_effect_completed", duration_ms=round(monotonic_ms(started), 2))
    return converted


class SessionEffect:
    """Keeps a session speaking while the server fails.

    ``report`` gets the reason when it changes and None when the effect works again.
    """

    def __init__(self, report: Callable[[EffectError | None], None]) -> None:
        self._report = report
        self._failure = ""
        self._retry_at = 0.0

    def apply(self, wav: bytes, cancelled: Callable[[], bool]) -> bytes:
        if time.monotonic() < self._retry_at:
            return wav
        try:
            result = apply_effect(wav, cancelled)
        except EffectError as exc:
            if exc.code in {UNAVAILABLE, TIMEOUT}:
                self._retry_at = time.monotonic() + _RETRY_AFTER_S
            self._note(exc)
            return wav
        self._note(None)
        return result

    def _note(self, failure: EffectError | None) -> None:
        code = failure.code if failure else ""
        if code != self._failure:
            self._failure = code
            self._report(failure)
