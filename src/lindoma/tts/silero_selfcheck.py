"""Explicit, offline v5.6 synthesis probe. Never opens an audio device."""
from __future__ import annotations

from collections.abc import Callable
from threading import Event
from typing import TYPE_CHECKING, Protocol, cast

if TYPE_CHECKING:
    from lindoma.user_paths import UserDataPaths


class ProbeEngine(Protocol):
    def is_ready(self, voice_id: str) -> bool: ...
    def speak(self, text: str, voice_id: str, speed: float, *, cancel_event: Event,
              allow_typographic_retry: bool) -> bytes: ...
    def close(self) -> None: ...


class EngineFactory(Protocol):
    def __call__(self, *, user_paths: UserDataPaths | None = None) -> ProbeEngine: ...


class Recorder(Protocol):
    def __call__(self, event: str, /, *, engine: str, case: int, stage: str,
                 outcome: str, duration_ms: int) -> None: ...

import io
import time
import wave
from dataclasses import dataclass

CASES = (
    ("Проверка местной озвучки.", 1.0),
    ("42", 0.94),
    ("Привет, chat! Всё хорошо? «Да».", 1.35),
    ("Ёжик вышел на прогулку.", 1.0),
)
VOICE_ID = "silero_ru_baya"


@dataclass(frozen=True)
class Result:
    passed: int
    attempted: int
    stage: str


def _valid_pcm(audio: object) -> bool:
    if not isinstance(audio, bytes) or len(audio) > 16 * 1024 * 1024:
        return False
    try:
        with wave.open(io.BytesIO(audio), "rb") as wav:
            n = wav.getnframes()
            if (wav.getnchannels(), wav.getsampwidth(), wav.getcomptype(), wav.getframerate()) != (1, 2, "NONE", 24000):
                return False
            if not (8000 <= wav.getframerate() <= 96000 and 0 < n <= len(audio) // 2):
                return False
            data = wav.readframes(n)
            return len(data) == n * 2 and bool(data.strip(b"\0"))
    except (ValueError, wave.Error, EOFError):
        return False


def run_check(cancel: Event, *, paths: UserDataPaths | None=None, progress: Callable[[int, int], None]=lambda _passed, _attempted: None, engine_factory: EngineFactory | None=None, record: Recorder | None=None) -> Result:
    """Owns its worker; does not borrow, download, repair or play anything."""
    from lindoma.tts.silero_engine import SileroEngine, SileroNotReadyError
    from lindoma.tts.silero_worker import STAGE_BY_STATUS
    engine: ProbeEngine | None = None
    passed = attempted = 0
    first_error = ""
    if record is None:
        from lindoma.core.logger import get_event_logger
        record = get_event_logger("tts", paths=paths).log
    try:
        for index, (text, speed) in enumerate(CASES, 1):
            t0 = time.monotonic()
            outcome, stage = "error", "protocol"
            try:
                if cancel.is_set():
                    stage = "cancel"
                else:
                    if engine is None:
                        engine = (engine_factory or SileroEngine)(user_paths=paths)
                    if not engine.is_ready(VOICE_ID):
                        stage = "not_ready"
                    else:
                        attempted += 1
                        data = engine.speak(text, VOICE_ID, speed, cancel_event=cancel, allow_typographic_retry=True)
                        stage = "audio"
                        if _valid_pcm(data):
                            outcome = "ok"
            except SileroNotReadyError:
                stage = "not_ready"
            except TimeoutError:
                stage = "timeout"
            except Exception as exc:
                code: object = getattr(exc, "stage_code", None)
                stage = cast(str, code) if code in (*STAGE_BY_STATUS.values(), "timeout", "cancel") else "protocol"
            if cancel.is_set() or stage == "cancel":
                outcome, stage = "cancelled", "cancel"
            if outcome == "ok":
                passed += 1
            elif not first_error:
                first_error = stage
            record("silero_selfcheck", engine="silero", case=index, stage=stage, outcome=outcome,
                   duration_ms=int(1000 * (time.monotonic() - t0)))
            progress(passed, index)
            if stage in ("not_ready", "cancel", "timeout", "model_system", "protocol"):
                return Result(passed, attempted, stage)
        return Result(passed, attempted, first_error or "ok")
    finally:
        if engine is not None:
            engine.close()
