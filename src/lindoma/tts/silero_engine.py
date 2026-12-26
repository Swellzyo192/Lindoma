"""Optional local Russian Silero adapter. The app never imports torch."""

from __future__ import annotations

import io
import json
import math
import os
import struct
import subprocess
import threading
import time
import wave
import weakref
from contextlib import contextmanager, nullcontext
from pathlib import Path

from lindoma.tts._base_types import BaseEngine
from lindoma.tts.silero_worker import (
    CIS_SPEAKERS,
    MAX_CIS_PROCESSED,
    MAX_REQUEST,
    MAX_TEXT,
    MAX_WAV,
    SAMPLE_RATE,
    SPEAKERS,
    STAGE_BY_STATUS,
    write_all,
)
from lindoma.voices.model import Voice, VoiceGender, VoicePreview, VoiceQuality, VoiceSource

SILERO_VOICE_IDS = tuple("silero_ru_" + s for s in SPEAKERS)
CIS_VOICE_IDS = tuple("silero_cis_" + s for s in CIS_SPEAKERS)
_NAMES = ("Айдар", "Байя", "Ксения", "Ксения (Xenia)", "Евгений")


class SileroNotReadyError(RuntimeError):
    """Explicit local request cannot run until optional dependencies are installed."""


class SileroWorkerError(RuntimeError):
    def __init__(self, message=None, *, stage_code="model_system", retryable=None):
        self.stage_code = (
            stage_code
            if stage_code in (*STAGE_BY_STATUS.values(), "cancel", "timeout")
            else "protocol"
        )
        self.retryable = (
            (message is None and self.stage_code == "model_system")
            if retryable is None
            else bool(retryable)
        )
        super().__init__(message or "Ошибка Silero")


class SileroTextError(SileroWorkerError, ValueError):
    """An isolated utterance error; the worker remains usable."""

    def __init__(self, message="Silero не смог обработать эту фразу", *, stage_code="model_input"):
        super().__init__(message, stage_code=stage_code, retryable=False)


class SileroExpandedLengthError(SileroTextError):
    """Adding spoken numbers exceeded the local model's input budget."""

    def __init__(self):
        super().__init__(
            "После преобразования чисел фраза слишком длинная", stage_code="normalization"
        )


def _read_exact(stream, n):
    data = bytearray()
    while len(data) < n:
        b = stream.read(n - len(data))
        if not b:
            raise EOFError
        data.extend(b)
    return bytes(data)


def _worker_env(threads=4, device="cpu"):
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
    if device not in ("cpu", "cuda") or type(threads) is not int or not 1 <= threads <= 16:
        raise ValueError("Invalid Silero CPU thread setting")
    env.update(
        LINDOMA_SILERO_CPU_THREADS=str(threads),
        OMP_NUM_THREADS=str(threads),
        MKL_NUM_THREADS=str(threads),
        CUDA_VISIBLE_DEVICES="0" if device == "cuda" else "",
    )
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
    name = "Silero RU (v5.6 / CIS)"
    is_cloud = False
    cpu_impact = "medium"
    ram_impact_mb = 600  # planning estimate, not a measured working set

    def __init__(self, cache_dir=None, *, user_paths=None):
        self._cache = Path(cache_dir) if cache_dir is not None else None
        self._user_paths = user_paths
        self._session = _Session()
        self._model_key = None
        self._failed_cuda = set()
        self._verify_check = None
        self.stream_available = threading.Event()
        self.stream_available.set()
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

    @property
    def active_compute_device(self):
        """Actual backend after completed inference; no model, text or device identifiers."""
        with self._session.lock:
            if (
                self._session.warm
                and self._session.process is not None
                and self._session.process.poll() is None
                and self._model_key
            ):
                return self._model_key[1]
        return None

    def _cache_for(self, voice_id):
        from lindoma.user_paths import silero_cache_for

        return (
            self._cache
            if self._cache is not None
            else silero_cache_for(voice_id, paths=self._user_paths)
        )

    def _installed_for(self, voice_id, device):
        from lindoma.tts import silero_assets as assets

        try:
            if device == "cuda" and os.name != "nt":
                return False
            cis = assets.is_cis(voice_id)
            cache = self._cache_for(voice_id)
            path = assets.model_path(cache, voice_id)
            size = path.stat().st_size
            expected = assets.CIS_BYTES if cis else assets.MODEL_BYTES
            return (
                path.is_file()
                and (
                    size == expected if expected is not None else 0 < size <= assets.MODEL_MAX_BYTES
                )
                and assets.python_path(cache, voice_id, device=device).is_file()
                and assets.has_runtime_receipt(cache, voice_id, device=device)
            )
        except (OSError, ValueError):
            return False

    def is_ready(self, voice_id=None):
        """Cheap manifest/receipt hint. Never hashes weights or initializes CUDA on GUI."""
        return self._installed_for(voice_id, "cpu") or self._installed_for(voice_id, "cuda")

    def list_voices(self):
        ready = self.is_ready()
        cis_ready = self.is_ready(CIS_VOICE_IDS[0])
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
        ] + [
            Voice(
                id=vid,
                name=speaker.removeprefix("ru_").capitalize() + " (CIS)",
                source=VoiceSource.SILERO,
                language="ru",
                language_name="Русский",
                quality=VoiceQuality.HIGH,
                is_local=cis_ready,
                tags=("neural", "offline", "MIT", "CIS"),
            )
            for vid, speaker in zip(CIS_VOICE_IDS, CIS_SPEAKERS)
        ]

    def supported_devices(self, voice_id=None):
        """CPU is supported; CUDA is advertised only for a locally probed installation."""
        return (
            ("cpu", "cuda")
            if (
                (voice_id in CIS_VOICE_IDS) not in self._failed_cuda
                and self._installed_for(voice_id, "cuda")
            )
            else ("cpu",)
        )

    def _plan(self, voice_id, available=None):
        from lindoma.core.settings_store import read_settings
        from lindoma.hardware.performance import resolve

        settings = (
            read_settings(self._user_paths.settings_file) if self._user_paths is not None else None
        )
        return resolve(
            "silero_cis" if voice_id in CIS_VOICE_IDS else "silero",
            available=self.supported_devices(voice_id) if available is None else available,
            settings=settings,
        )

    def cold_budget_seconds(self, voice_id=None):
        """Startup budget for the caller; only reads config and cheap receipt hints."""
        return 180.0 if self._plan(voice_id or SILERO_VOICE_IDS[0]).device == "cuda" else 45.0

    def ensure_voice(self, voice_id):
        if voice_id not in CIS_VOICE_IDS and voice_id not in SILERO_VOICE_IDS:
            raise ValueError("Неизвестный голос Silero")
        plan = self._plan(voice_id)
        # With both runtimes independently selectable, a GPU-only installation
        # must not be reported ready for an explicit CPU policy.
        ready = self.is_ready(voice_id) if voice_id in CIS_VOICE_IDS else self.is_ready()
        if plan.device == "cpu" and self._installed_for(voice_id, "cuda"):
            ready = self._installed_for(voice_id, "cpu")
        if not ready:
            raise SileroNotReadyError(
                "Установите проверенные модель и среду Silero для выбранного устройства."
            )
        return plan

    def _command(self, voice_id=None, *, device="cpu", check_cancelled=None):
        from lindoma.tts import silero_assets as assets

        cis = assets.is_cis(voice_id)
        cmd = [
            str(
                assets.verified_python(
                    self._cache_for(voice_id),
                    voice_id,
                    device=device,
                    check_cancelled=check_cancelled or self._verify_check,
                )
            ),
            "-I",
            "-B",
            "-u",
            str(Path(__file__).with_name("silero_worker.py").resolve()),
            str(assets.model_path(self._cache_for(voice_id), voice_id)),
            assets.CIS_SHA256 if cis else assets.MODEL_SHA256,
            str(assets.CIS_BYTES if cis else assets.MODEL_BYTES or 0),
            str(assets.MODEL_MAX_BYTES),
        ]
        if device == "cuda":
            speaker = voice_id.removeprefix("silero_cis_" if cis else "silero_ru_")
            cmd.extend(("--worker-cuda", speaker))
        return cmd

    def _wait_done(self, done, seconds, p, generation, cancel_event):
        deadline = time.monotonic() + seconds
        while True:
            if generation != self._session.generation or (
                cancel_event is not None and cancel_event.is_set()
            ):
                self._session.stop(p)
                raise SileroWorkerError("Синтез Silero отменён", stage_code="cancel")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            if done.wait(min(0.05, remaining)):
                return True

    def _before_payload(self, plan, voice_id, cancel_event, generation, stage=None):
        """Verify/start in the synthesis thread; no user payload reaches a failing GPU."""
        cis = voice_id in CIS_VOICE_IDS

        def check():
            if (
                cancel_event is not None and cancel_event.is_set()
            ) or generation != self._session.generation:
                raise SileroWorkerError("Синтез Silero отменён", stage_code="cancel")

        for _ in range(2):
            check()
            key = ("cis-nostress" if cis else "official", plan.device, plan.threads)
            if self._model_key != key and self._session.process is not None:
                self._session.stop()
                generation += 1
                check()
            self._model_key = key
            with self._session.lock:
                check()
                p = self._session.process
                if p is not None and p.poll() is None:
                    return p, generation
                if p is not None:
                    for pipe in (p.stdin, p.stdout):
                        if pipe is not None:
                            pipe.close()
                    self._session.process = None
                    self._session.warm = False
            try:
                # The integrity scan can read gigabytes. Do NOT hold the session
                # lock: Stop stays responsive while the synthesis thread verifies.
                self._verify_check = check
                try:
                    with stage("integrity", plan.device) if stage else nullcontext():
                        cmd = (
                            self._command(voice_id, device="cuda", check_cancelled=check)
                            if plan.device == "cuda"
                            else self._command(voice_id)
                            if cis
                            else self._command()
                        )
                finally:
                    self._verify_check = None
                with self._session.lock:
                    check()
                    with stage("worker_spawn", plan.device) if stage else nullcontext():
                        p = subprocess.Popen(
                            cmd,
                            cwd=Path(cmd[0]).parent,
                            stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL,
                            bufsize=0,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            env=_worker_env(plan.threads, plan.device),
                        )
                    self._session.process = p
                if plan.device != "cuda":
                    return p, generation
                done, ok = threading.Event(), []

                def ready():
                    try:
                        ok.append(_read_exact(p.stdout, 4) == b"SCG1")
                    except (EOFError, OSError, ValueError):
                        pass
                    finally:
                        done.set()

                threading.Thread(
                    target=ready, daemon=True, name="lindoma-silero-cuda-probe"
                ).start()
                with stage("gpu_probe", plan.device) if stage else nullcontext():
                    passed = self._wait_done(
                        done, max(90.0, self._deadline), p, generation, cancel_event
                    ) and ok == [True]
                    if not passed and stage:
                        stage.failed = True
                if passed:
                    check()
                    return p, generation
            except (OSError, ValueError):
                if plan.device != "cuda":
                    raise SileroNotReadyError(
                        "Не удалось запустить локальный модуль Silero."
                    ) from None
            check()
            if self._session.process is not None:
                self._session.stop(self._session.process)
                generation += 1
            check()
            # Manual CUDA must fail explicitly. Auto can choose a separately
            # installed CPU only BEFORE sending any user text to the worker.
            self._failed_cuda.add(cis)
            import logging

            logging.getLogger(__name__).warning(
                "Silero CUDA preflight failed; accelerator disabled for engine session"
            )
            plan = self._plan(voice_id, available=("cpu",))
            if plan.device != "cpu" or not self._installed_for(voice_id, "cpu"):
                from lindoma.hardware.performance import PerformanceUnavailable

                raise PerformanceUnavailable(
                    "Silero CUDA probe failed; verified CPU runtime unavailable"
                )
        raise SileroNotReadyError("Не удалось запустить локальный модуль Silero.")

    def _exchange(self, p, payload):
        write_all(p.stdin, struct.pack(">I", len(payload)) + payload)
        p.stdin.flush()
        status, n = struct.unpack(">BI", _read_exact(p.stdout, 5))
        if status == 3 and n <= 600000:
            # At most one optional timing frame before a normal response.
            try:
                from lindoma.core.logger import get_event_logger

                get_event_logger("tts", paths=self._user_paths).log(
                    "silero_prepare_stage",
                    engine="silero",
                    stage="model_load",
                    duration_ms=n,
                    outcome="ok",
                )
            except Exception:
                pass
            status, n = struct.unpack(">BI", _read_exact(p.stdout, 5))
        if status == 2 and n == 0:
            raise SileroTextError("Silero не смог обработать эту фразу")
        if status in STAGE_BY_STATUS and n == 0:
            cls = SileroTextError if status in (5, 6, 7, 8) else SileroWorkerError
            raise cls("Ошибка обработки Silero", stage_code=STAGE_BY_STATUS[status])
        if status == 1 and n == 0:
            raise SileroWorkerError("Ошибка выполнения Silero", stage_code="model_system")
        if status not in (0, 12) or not 44 < n <= MAX_WAV:
            raise SileroWorkerError("Некорректный ответ процесса Silero", stage_code="protocol")
        data = _read_exact(p.stdout, n)
        try:
            with wave.open(io.BytesIO(data)) as w:
                if (
                    (w.getframerate(), w.getsampwidth(), w.getnchannels()) != (SAMPLE_RATE, 2, 1)
                    or w.getcomptype() != "NONE"
                    or n != 44 + 2 * w.getnframes()
                    or not any(memoryview(data)[44:])
                ):
                    raise SileroWorkerError("Некорректный формат WAV Silero", stage_code="audio")
        except (wave.Error, EOFError, ValueError):
            raise SileroWorkerError("Некорректный формат WAV Silero", stage_code="audio") from None
        if status == 12:
            try:
                from lindoma.core.logger import get_event_logger

                get_event_logger("tts", paths=self._user_paths).log(
                    "silero_frontend_recovered", engine="silero", stage="model_input", outcome="ok"
                )
            except Exception:
                pass
        return data

    def speak(
        self,
        text: str,
        voice_id: str,
        speed: float = 1.0,
        *,
        cancel_event=None,
        accent_mode=None,
        allow_typographic_retry=False,
    ) -> bytes:
        # An audition may follow a selection while its silent probe is in flight.
        while not self.stream_available.wait(0.05):
            if cancel_event is not None and cancel_event.is_set():
                raise SileroWorkerError("Синтез Silero отменён", stage_code="cancel")
        generation = self._session.generation
        plan = self.ensure_voice(voice_id)
        from lindoma.tts.silero_text import SileroInputError, prepare_silero_speech

        try:
            text = prepare_silero_speech(text, voice_id)
        except SileroInputError as exc:
            if exc.code == "expanded_length":
                raise SileroExpandedLengthError from None
            raise SileroTextError(
                "Текст не подходит для озвучки Silero", stage_code="normalization"
            ) from None
        if (
            not isinstance(speed, (int, float))
            or isinstance(speed, bool)
            or not math.isfinite(speed)
            or not 0.5 <= speed <= 2.0
        ):
            raise SileroTextError("Silero: скорость от 0.5 до 2.0", stage_code="request")
        cis = voice_id in CIS_VOICE_IDS
        speaker = voice_id.removeprefix("silero_cis_" if cis else "silero_ru_")
        if cis and accent_mode is None:
            from lindoma.tts.accent_config import AccentNotReadyError, prepare_cis

            try:
                text, accent_mode = prepare_cis(text)
            except AccentNotReadyError:
                raise SileroNotReadyError(
                    "Выбранный модуль ударений Silero CIS не готов."
                ) from None
        if (cis and accent_mode not in ("auto", "premarked")) or (
            not cis and accent_mode is not None
        ):
            raise SileroTextError("Некорректный профиль ударений", stage_code="accent")
        # Host-added stress marks count in the worker protocol length limit.
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > (MAX_CIS_PROCESSED if cis else MAX_TEXT)
        ):
            raise SileroTextError(
                "Silero: превышена длина обработанного текста", stage_code="accent"
            )
        request = {"text": text, "speaker": speaker, "speed": speed}
        # Only streams that checked this exact alternate against their active
        # moderation policy can opt in. Never rewrite a CIS accentor's output.
        if not cis and allow_typographic_retry is True:
            from lindoma.tts.silero_text import silero_fallback_text

            alternative = silero_fallback_text(text)
            if alternative is not None:
                request["alternative"] = alternative
        if cis:
            request["accent_mode"] = accent_mode
        payload = json.dumps(request, ensure_ascii=False).encode("utf-8")
        if len(payload) > MAX_REQUEST and "alternative" in request:
            # Drop the optional repair, never reject a valid primary frame.
            del request["alternative"]
            payload = json.dumps(request, ensure_ascii=False).encode("utf-8")
        if len(payload) > MAX_REQUEST:
            raise SileroTextError("Silero: превышен размер запроса", stage_code="request")
        if not self._active.acquire(blocking=False):
            raise SileroWorkerError("Silero занят предыдущим запросом")
        try:

            @contextmanager
            def cold_stage(name, backend=None):
                start = time.monotonic()
                outcome = "error"
                try:
                    yield
                    outcome = "ok"
                finally:
                    try:
                        from lindoma.core.logger import get_event_logger

                        get_event_logger("tts", paths=self._user_paths).log(
                            "silero_prepare_stage",
                            engine="silero",
                            stage=name,
                            outcome=outcome,
                            compute_device=backend,
                            duration_ms=int(1000 * (time.monotonic() - start)),
                        )
                    except Exception:
                        pass

            p, generation = self._before_payload(
                plan, voice_id, cancel_event, generation, stage=cold_stage
            )
            return self._request(p, generation, payload, cancel_event)
        finally:
            self._active.release()

    def _request(self, p, generation, payload, cancel_event, *, publish=True):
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
        if not self._wait_done(done, self._deadline, p, generation, cancel_event):
            if (
                cancel_event is not None and cancel_event.is_set()
            ) or generation != self._session.generation:
                self._session.stop(p)
                raise SileroWorkerError("Синтез Silero отменён", stage_code="cancel")
            self._session.stop(p)
            raise SileroWorkerError(
                "Истекло время ожидания Silero", stage_code="timeout", retryable=True
            )
        if (
            cancel_event is not None and cancel_event.is_set()
        ) or generation != self._session.generation:
            raise SileroWorkerError("Синтез Silero отменён", stage_code="cancel")
        if result and isinstance(result[0], SileroTextError):
            raise result[0]
        if not result or not isinstance(result[0], bytes):
            self._session.stop(p)
            if result and isinstance(result[0], SileroWorkerError):
                raise result[0]
            if result and isinstance(result[0], (EOFError, OSError)):
                raise SileroWorkerError(
                    "Связь с процессом Silero прервана", stage_code="protocol", retryable=True
                ) from None
            raise SileroWorkerError(
                "Silero не создал WAV. Если ошибка повторяется, переустановите дополнительный пакет."
            ) from None
        with self._session.lock:
            if (
                (cancel_event is not None and cancel_event.is_set())
                or generation != self._session.generation
                or self._session.process is not p
            ):
                raise SileroWorkerError("Синтез Silero отменён", stage_code="cancel")
            if publish:
                self._session.warm = True
            return result[0]

    def prepare(self, voice_id, *, cancel_event=None):
        """Prime an installed local worker, without user input, playback or downloads.

        Call on a background thread. False means another owner is active; a
        non-cancellation failure leaves the engine retryable on demand.
        """
        generation = self._session.generation
        if not self._active.acquire(blocking=False):
            return False
        p = None
        started = time.monotonic()
        device = None

        def emit(name, began, outcome, backend):
            try:
                from lindoma.core.logger import get_event_logger

                fields = dict(
                    engine="silero",
                    stage=name,
                    duration_ms=int((time.monotonic() - began) * 1000),
                    outcome=outcome,
                )
                if backend in ("cpu", "cuda"):
                    fields["compute_device"] = backend
                get_event_logger("tts", paths=self._user_paths).log(
                    "silero_prepare_stage", **fields
                )
            except Exception:
                pass

        def failure():
            return "cancelled" if cancel_event is not None and cancel_event.is_set() else "error"

        @contextmanager
        def stage(name, backend=None):
            began = time.monotonic()
            stage.failed = False
            try:
                yield
            except BaseException:
                emit(name, began, failure(), backend)
                raise
            else:
                emit(name, began, "error" if stage.failed else "ok", backend)

        outcome = "ok"
        try:
            with stage("hardware_plan"):
                plan = self.ensure_voice(voice_id)
            device = plan.device
            p, generation = self._before_payload(
                plan, voice_id, cancel_event, generation, stage=stage
            )
            device = self._model_key[1]

            def ensure_current():
                if (
                    (cancel_event is not None and cancel_event.is_set())
                    or self._session.generation != generation
                    or self._session.process is not p
                ):
                    raise SileroWorkerError("Прогрев Silero отменён", stage_code="cancel")

            with self._session.lock:
                ensure_current()
                if self._session.warm:
                    return True
                # A CUDA process is returned only after a validated synthetic
                # inference handshake; the chosen Auto plan may instead be CPU.
                if self._model_key[1] == "cuda":
                    self._session.warm = True
                    return True
            speaker = voice_id.removeprefix(
                "silero_cis_" if voice_id in CIS_VOICE_IDS else "silero_ru_"
            )
            request = {"text": "Проверка.", "speaker": speaker, "speed": 1.0}
            if voice_id in CIS_VOICE_IDS:
                # Match the configured frontend without reading any chat draft.
                from lindoma.tts.accent_config import prepare_cis

                request["text"], request["accent_mode"] = prepare_cis(request["text"])
            with stage("warm_probe", device):
                pcm = self._request(
                    p, generation, json.dumps(request).encode("ascii"), cancel_event, publish=False
                )
                if not any(memoryview(pcm)[44:]):
                    raise SileroWorkerError(
                        "Silero вернул пустой проверочный сигнал", stage_code="audio"
                    )
            with self._session.lock:
                ensure_current()
                self._session.warm = True
            return True
        except BaseException:
            outcome = failure()
            if p is not None:
                self._session.stop(p)
            raise
        finally:
            self._active.release()
            emit("total", started, outcome, device)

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
