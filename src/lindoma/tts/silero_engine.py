"""Optional local Silero adapter. The app never imports torch."""

from __future__ import annotations

import io
import json
import math
import os
import struct
import subprocess
import threading
import wave
import weakref
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from typing_extensions import override

from lindoma.tts import silero_worker
from lindoma.tts._base_types import BaseEngine
from lindoma.tts.silero_errors import (
    BUSY,
    CANCELLED,
    DAMAGED,
    NO_MEMORY,
    NOT_INSTALLED,
    PHRASE,
    PROCESS_FAILED,
    TIMEOUT,
    SileroError,
    start_failure,
)
from lindoma.tts.silero_text import prepare_silero_speech
from lindoma.tts.silero_worker import (
    MAX_REQUEST,
    MAX_WAV,
    SAMPLE_RATE,
    SPEAKERS,
    write_all,
)
from lindoma.user_paths import current
from lindoma.voices.model import Voice, VoiceGender, VoicePreview, VoiceQuality, VoiceSource

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from lindoma.tts.silero_assets import SileroPackage

_PREFIX = "silero_ru_"
_NAMES = ("Айдар", "Байя", "Ксения", "Ксения (Xenia)", "Евгений")
SILERO_VOICES = tuple(
    Voice(
        id=_PREFIX + speaker,
        name=name,
        source=VoiceSource.SILERO,
        language="ru",
        language_name="Русский",
        quality=VoiceQuality.HIGH,
        gender=VoiceGender.MALE if speaker in ("aidar", "eugene") else VoiceGender.FEMALE,
        tags=("neural", "offline", "CC BY-NC-SA 4.0"),
    )
    for speaker, name in zip(SPEAKERS, _NAMES, strict=True)
)
SILERO_VOICE_IDS = tuple(voice.id for voice in SILERO_VOICES)

# What the process reports; anything else means that it crashed or is not ours.
_REPORTED = {
    silero_worker.DAMAGED: DAMAGED,
    silero_worker.NO_MEMORY: NO_MEMORY,
    silero_worker.PHRASE: PHRASE,
}


class SileroNotReadyError(SileroError):
    """The package must be installed before any request."""


class SileroWorkerError(SileroError):
    """A request to the installed package failed."""


def _read_exact(stream, n):
    data = bytearray()
    while len(data) < n:
        b = stream.read(n - len(data))
        if not b:
            raise EOFError
        data.extend(b)
    return bytes(data)


def _read_reply(p: subprocess.Popen[bytes]) -> bytes:
    status, size = struct.unpack(">BI", _read_exact(p.stdout, 5))
    if status != silero_worker.OK or size > MAX_WAV:
        raise SileroWorkerError(_REPORTED.get(status, PROCESS_FAILED))
    return _read_exact(p.stdout, size)


def _close_pipes(p: subprocess.Popen[bytes]) -> None:
    for pipe in (p.stdin, p.stdout):
        if pipe is not None:
            pipe.close()


def _worker_env():
    """Only nonsecret OS/runtime necessities; do not inherit Twitch credentials,
    proxies, Python injection variables or a user-controlled PATH.
    """
    allowed = (
        "SYSTEMROOT",
        "WINDIR",
        "SYSTEMDRIVE",
        "TEMP",
        "TMP",
        "TMPDIR",
        "USERPROFILE",
        "HOME",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
    )
    env = {k: os.environ[k] for k in allowed if k in os.environ}
    if os.name == "nt":
        windir = env.get("SYSTEMROOT") or env.get("WINDIR")
        if windir:
            env["PATH"] = os.pathsep.join((str(Path(windir) / "System32"), windir))
    else:
        env["PATH"] = os.defpath
    env.update(OMP_NUM_THREADS="4", MKL_NUM_THREADS="4", CUDA_VISIBLE_DEVICES="")
    return env


class _Session:
    """One owned process; cancel may interrupt blocking pipe I/O from any thread."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process: subprocess.Popen[bytes] | None = None
        self.generation = 0
        self.warm = False

    def stop(self, expected=None):
        with self.lock:
            if expected is not None and self.process is not expected:
                return
            self.generation += 1
            p, self.process = self.process, None
            self.warm = False
        if p is None:
            return
        try:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=0.5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            # Pipes are unbuffered. Kill before close to unblock I/O on Windows.
            _close_pipes(p)


class SileroEngine(BaseEngine):
    id = "silero"
    name = "Silero v5.6 RU (local)"
    is_cloud = False
    cpu_impact = "medium"
    ram_impact_mb = 600  # planning estimate, not a measured working set
    voices: ClassVar[tuple[Voice, ...]] = SILERO_VOICES
    id_prefix = _PREFIX
    package_name = "ru"  # a key of silero_assets.PACKAGES

    def __init__(self, cache_dir: Path | str | None = None) -> None:
        self._cache = Path(cache_dir) if cache_dir is not None else current().cache_dir / "silero"
        self._session = _Session()
        self._active = threading.Lock()
        # Of the engine itself, for callers without limits of their own.
        self._deadline = 45.0
        self._loading_limit = 120.0
        self._finalizer = weakref.finalize(self, self._session.stop)

    @property
    def has_warm_worker(self):
        with self._session.lock:
            return (
                self._session.warm
                and self._session.process is not None
                and self._session.process.poll() is None
            )

    @property
    def _package(self) -> SileroPackage:
        from lindoma.tts.silero_assets import PACKAGES

        return PACKAGES[self.package_name]

    def is_ready(self) -> bool:
        from lindoma.tts import silero_assets as assets

        try:
            installed = assets.python_path(self._cache).is_file()
        except (OSError, ValueError):
            return False
        return installed and assets.files_present(self._cache, self._package)

    def list_voices(self):
        ready = self.is_ready()
        return [replace(voice, is_local=ready) for voice in self.voices]

    def ensure_voice(self, voice_id: str) -> None:
        if all(voice.id != voice_id for voice in self.voices):
            raise ValueError("Неизвестный голос Silero")
        if not self.is_ready():
            raise SileroNotReadyError(self._missing_part())

    def _missing_part(self) -> str:
        from lindoma.tts.silero_assets import file_path

        try:
            installed = file_path(self._cache, self._package.model).exists()
        except ValueError:  # a link in place of the package
            installed = True
        return DAMAGED if installed else NOT_INSTALLED

    def _command(self):
        from lindoma.tts import silero_assets as assets

        return [
            str(assets.python_path(self._cache)),
            "-I",
            "-u",
            str(Path(__file__).with_name("silero_worker.py").resolve()),
            *(
                argument
                for file in self._package.files
                for argument in (
                    str(assets.file_path(self._cache, file)),
                    file.sha256,
                    str(file.size),
                )
            ),
        ]

    def _start_process(self) -> subprocess.Popen[bytes]:
        try:
            return subprocess.Popen(
                self._command(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env=_worker_env(),
            )
        except OSError as exc:
            raise SileroWorkerError(start_failure(exc)) from exc

    def _exchange(self, p: subprocess.Popen[bytes], payload: bytes) -> bytes:
        write_all(p.stdin, struct.pack(">I", len(payload)) + payload)
        data = _read_reply(p)
        with wave.open(io.BytesIO(data)) as w:
            if (
                (w.getframerate(), w.getsampwidth(), w.getnchannels()) != (SAMPLE_RATE, 2, 1)
                or w.getcomptype() != "NONE"
                or len(data) != 44 + 2 * w.getnframes()
                or not w.getnframes()
            ):
                raise SileroWorkerError(PROCESS_FAILED)
        return data

    def _wait_for(
        self,
        p: subprocess.Popen[bytes],
        call: Callable[[], bytes],
        limit_s: float,
        cancelled: Callable[[], bool],
    ) -> bytes:
        """Return the reply; stop the process unless it stays usable."""
        replies: list[bytes | SileroWorkerError] = []
        done = threading.Event()

        def run() -> None:
            try:
                replies.append(call())
            except SileroWorkerError as exc:
                replies.append(exc)
            except (EOFError, OSError, ValueError, wave.Error):
                replies.append(SileroWorkerError(PROCESS_FAILED))
            finally:
                done.set()

        threading.Thread(target=run, daemon=True, name="lindoma-silero-ipc").start()
        if not done.wait(limit_s):
            self._session.stop(p)
            raise SileroWorkerError(TIMEOUT)
        reply = replies[0]
        was_cancelled = cancelled()
        if isinstance(reply, SileroWorkerError) and reply.code != PHRASE:
            self._session.stop(p)
        if was_cancelled:
            raise SileroWorkerError(CANCELLED)
        if isinstance(reply, SileroWorkerError):
            raise reply
        return reply

    def _ready_process(self, cancelled: Callable[[], bool]) -> subprocess.Popen[bytes]:
        """Return the running process, or start one and wait for its self-check."""
        with self._session.lock:
            if cancelled():
                raise SileroWorkerError(CANCELLED)
            p = self._session.process
            if p is not None and p.poll() is None:
                self._session.warm = True
                return p
            if p is not None:
                # It crashed between two messages, which must not cost the next one.
                _close_pipes(p)
            self._session.process = None
            self._session.warm = False
            p = self._session.process = self._start_process()
        self._wait_for(p, lambda: _read_reply(p), self._loading_limit, cancelled)
        with self._session.lock:
            self._session.warm = True
        return p

    def _cancel_check(self, cancel_event: threading.Event | None) -> Callable[[], bool]:
        generation = self._session.generation

        def cancelled() -> bool:
            return self._session.generation != generation or (
                cancel_event is not None and cancel_event.is_set()
            )

        return cancelled

    @contextmanager
    def _one_call(self) -> Generator[None]:
        if not self._active.acquire(blocking=False):
            raise SileroWorkerError(BUSY)
        try:
            yield
        finally:
            self._active.release()

    def warm_up(self, voice_id: str, cancel_event: threading.Event | None = None) -> None:
        """Start the process and load the model before the first phrase."""
        cancelled = self._cancel_check(cancel_event)
        self.ensure_voice(voice_id)
        with self._one_call():
            p = self._ready_process(cancelled)
            if self._package.accentor is not None:
                # The accentor of a language takes seconds to load with its first phrase.
                payload = self._payload("Проверка.", voice_id, 1.0)
                self._wait_for(
                    p, lambda: self._exchange(p, payload), self._loading_limit, cancelled
                )

    def _payload(self, text: str, voice_id: str, speed: float) -> bytes:
        payload = json.dumps(
            {"text": text, "speaker": voice_id.removeprefix(self.id_prefix), "speed": speed},
            ensure_ascii=False,
        ).encode("utf-8")
        if len(payload) > MAX_REQUEST:
            raise ValueError("Silero: превышен размер запроса")
        return payload

    @override
    def speak(
        self,
        text: str,
        voice_id: str,
        speed: float = 1.0,
        *,
        cancel_event: threading.Event | None = None,
    ) -> bytes:
        cancelled = self._cancel_check(cancel_event)
        self.ensure_voice(voice_id)
        text = prepare_silero_speech(text, voice_id)
        if not math.isfinite(speed) or not 0.5 <= speed <= 2.0:
            raise ValueError("Silero: скорость от 0.5 до 2.0")
        payload = self._payload(text, voice_id, speed)
        with self._one_call():
            p = self._ready_process(cancelled)
            return self._wait_for(p, lambda: self._exchange(p, payload), self._deadline, cancelled)

    def cancel(self):
        self._session.stop()

    close = cancel

    def generate_file(self, text, voice_id, output_path, speed=1.0):
        wav = self.speak(text, voice_id, speed)
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(wav)
        return output_path

    def preview(self, voice_id, sample_text):
        data = self.speak(sample_text[:120], voice_id)
        with wave.open(io.BytesIO(data)) as w:
            return VoicePreview(voice_id, data, round(w.getnframes() * 1000 / SAMPLE_RATE), self.id)
