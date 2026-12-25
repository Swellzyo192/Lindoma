"""Optional local Russian Silero adapter. The app never imports torch."""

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
from pathlib import Path

from lindoma.tts._base_types import BaseEngine
from lindoma.tts.silero_worker import (
    MAX_REQUEST,
    MAX_TEXT,
    MAX_WAV,
    SAMPLE_RATE,
    SPEAKERS,
    write_all,
)
from lindoma.user_paths import current
from lindoma.voices.model import Voice, VoiceGender, VoicePreview, VoiceQuality, VoiceSource

SILERO_VOICE_IDS = tuple("silero_ru_" + s for s in SPEAKERS)
_NAMES = ("Айдар", "Байя", "Ксения", "Ксения (Xenia)", "Евгений")


class SileroNotReadyError(RuntimeError):
    """Explicit local request cannot run until optional dependencies are installed."""


class SileroWorkerError(RuntimeError):
    pass


def _read_exact(stream, n):
    data = bytearray()
    while len(data) < n:
        b = stream.read(n - len(data))
        if not b:
            raise EOFError
        data.extend(b)
    return bytes(data)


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

    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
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
            for pipe in (p.stdin, p.stdout):
                if pipe is not None:
                    pipe.close()


class SileroEngine(BaseEngine):
    id = "silero"
    name = "Silero v5.6 RU (local)"
    is_cloud = False
    cpu_impact = "medium"
    ram_impact_mb = 600  # planning estimate, not a measured working set

    def __init__(self, cache_dir=None):
        self._cache = Path(cache_dir) if cache_dir is not None else current().cache_dir / "silero"
        self._session = _Session()
        self._active = threading.Lock()
        self._deadline = 45.0
        self._finalizer = weakref.finalize(self, self._session.stop)

    @property
    def has_warm_worker(self):
        with self._session.lock:
            return (
                self._session.warm
                and self._session.process is not None
                and self._session.process.poll() is None
            )

    def is_ready(self) -> bool:
        from lindoma.tts import silero_assets as assets

        try:
            path = assets.model_path(self._cache)
            size = path.stat().st_size
            return (
                bool(assets.MODEL_SHA256)
                and path.is_file()
                and (
                    size == assets.MODEL_BYTES
                    if assets.MODEL_BYTES is not None
                    else 0 < size <= assets.MODEL_MAX_BYTES
                )
                and assets.python_path(self._cache).is_file()
            )
        except (OSError, ValueError):
            return False

    def list_voices(self):
        ready = self.is_ready()
        return [
            Voice(
                id=vid,
                name=name,
                source=VoiceSource.SILERO,
                language="ru",
                language_name="Русский",
                quality=VoiceQuality.HIGH,
                gender=(VoiceGender.MALE if speaker in ("aidar", "eugene") else VoiceGender.FEMALE),
                is_local=ready,
                tags=("neural", "offline", "CC BY-NC-SA 4.0"),
            )
            for vid, name, speaker in zip(SILERO_VOICE_IDS, _NAMES, SPEAKERS)
        ]

    def ensure_voice(self, voice_id):
        if voice_id not in SILERO_VOICE_IDS:
            raise ValueError("Неизвестный голос Silero")
        if not self.is_ready():
            raise SileroNotReadyError("Установите дополнительный пакет Silero v5.6 RU.")

    def _command(self):
        from lindoma.tts import silero_assets as assets

        return [
            str(assets.python_path(self._cache)),
            "-I",
            "-u",
            str(Path(__file__).with_name("silero_worker.py").resolve()),
            str(assets.model_path(self._cache)),
            assets.MODEL_SHA256,
            str(assets.MODEL_BYTES or 0),
            str(assets.MODEL_MAX_BYTES),
        ]

    def _exchange(self, p, payload):
        write_all(p.stdin, struct.pack(">I", len(payload)) + payload)
        p.stdin.flush()
        status, n = struct.unpack(">BI", _read_exact(p.stdout, 5))
        if status != 0 or not 44 < n <= MAX_WAV:
            raise SileroWorkerError(
                "Ошибка синтеза Silero. Проверьте установку модели и пакета CPU."
            )
        data = _read_exact(p.stdout, n)
        with wave.open(io.BytesIO(data)) as w:
            if (
                (w.getframerate(), w.getsampwidth(), w.getnchannels()) != (SAMPLE_RATE, 2, 1)
                or w.getcomptype() != "NONE"
                or n != 44 + 2 * w.getnframes()
            ):
                raise SileroWorkerError("Некорректный формат WAV Silero")
        return data

    def speak(self, text: str, voice_id: str, speed: float = 1.0, *, cancel_event=None) -> bytes:
        generation = self._session.generation
        self.ensure_voice(voice_id)
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            raise ValueError(f"Silero: требуется текст от 1 до {MAX_TEXT} символов")
        if not math.isfinite(speed) or not 0.5 <= speed <= 2.0:
            raise ValueError("Silero: скорость от 0.5 до 2.0")
        payload = json.dumps(
            {"text": text, "speaker": voice_id.removeprefix("silero_ru_"), "speed": speed},
            ensure_ascii=False,
        ).encode("utf-8")
        if len(payload) > MAX_REQUEST:
            raise ValueError("Silero: превышен размер запроса")
        if not self._active.acquire(blocking=False):
            raise SileroWorkerError("Silero занят предыдущим запросом")
        try:
            with self._session.lock:
                if (
                    cancel_event is not None and cancel_event.is_set()
                ) or generation != self._session.generation:
                    raise SileroWorkerError("Синтез Silero отменён")
                p = self._session.process
                if p is not None and p.poll() is not None:
                    # An idle child may have crashed between chat messages.
                    # Its request had already completed, so don't drop the next one.
                    for pipe in (p.stdin, p.stdout):
                        if pipe is not None:
                            pipe.close()
                    self._session.process = p = None
                    self._session.warm = False
                if p is None:
                    try:
                        p = subprocess.Popen(
                            self._command(),
                            stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL,
                            bufsize=0,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            env=_worker_env(),
                        )
                    except OSError:
                        raise SileroNotReadyError(
                            "Не удалось запустить локальный модуль Silero."
                        ) from None
                    self._session.process = p
            result = []
            done = threading.Event()

            def run():
                try:
                    result.append(self._exchange(p, payload))
                except (EOFError, OSError, ValueError, wave.Error, SileroWorkerError) as exc:
                    result.append(exc)
                finally:
                    done.set()

            threading.Thread(target=run, daemon=True, name="lindoma-silero-ipc").start()
            if not done.wait(self._deadline):
                self._session.stop(p)
                raise SileroWorkerError("Истекло время ожидания Silero")
            if not result or not isinstance(result[0], bytes):
                self._session.stop(p)
                raise SileroWorkerError(
                    "Silero не создал WAV. Если ошибка повторяется, переустановите дополнительный пакет."
                ) from None
            with self._session.lock:
                if (
                    (cancel_event is not None and cancel_event.is_set())
                    or generation != self._session.generation
                    or self._session.process is not p
                ):
                    raise SileroWorkerError("Синтез Silero отменён")
                self._session.warm = True
                return result[0]
        finally:
            self._active.release()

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
