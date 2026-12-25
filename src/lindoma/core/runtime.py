"""Simple-mode runtime — the chat -> FIFO -> synth -> play pipeline.

Extracted from ``scripts/test_twitch_slice.py`` (step 3) so the GUI simple
mode and the slice scripts share ONE copy of the logic:

    chat message -> clamp -> FIFO queue -> sequential worker
    (voice loaded once via ensure_voice, then synth -> play in order; the next
    message is synthesized while the current one plays) + auto-reconnect on
    permanent websocket close.

``SimpleModeController`` is headless (no Qt): status arrives through an
``on_status(text, kind)`` callback, so the GUI can marshal it onto the Qt
thread while unit tests drive the controller with fake engines and a fake
chat listener.
"""

from __future__ import annotations

import asyncio
import inspect
import io
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NamedTuple, cast

from lindoma.chat.listeners import ChatEventListener, clamp_text
from lindoma.core import audio_devices
from lindoma.core.logger import get_logger, monotonic_ms
from lindoma.core.message_filters import (
    FilterSettings,
    MessageFilter,
    load_synthesis_timeout_s,
)
from lindoma.core.voice_downloader import installed_piper_voices, is_voice_installed
from lindoma.core.voice_settings import (
    DEFAULT_SPEED,
    VoiceTuning,
    get_voice_tuning,
    save_voice_tuning,
)

DEFAULT_VOICE = "ru_RU-irina-medium"
FALLBACK_VOICE = "ru_RU-irina-medium"
MAX_TEXT = 200
QUEUE_SIZE = 100

# G4: a single synthesis/playback failure only skips that message; the stream
# stops after this many failures IN A ROW. Named constant, not a magic number.
MAX_CONSECUTIVE_FAILURES = 3

# Network errors that trigger the Piper fallback (same set as the edge slice).
try:
    import aiohttp

    NETWORK_ERRORS: tuple[type[BaseException], ...] = (OSError, aiohttp.ClientError)
except ImportError:  # pragma: no cover — aiohttp ships with edge-tts
    NETWORK_ERRORS = (OSError,)
try:
    from edge_tts.exceptions import EdgeTTSException

    NETWORK_ERRORS = NETWORK_ERRORS + (EdgeTTSException,)
except ImportError:  # pragma: no cover
    pass


@dataclass(frozen=True)
class VoiceOption:
    """A curated voice offered by the simple-mode GUI."""

    id: str
    label: str
    engine: str  # "piper" | "edge"
    is_default: bool = False


# Curated list for the simple mode (5-10 voices, step 6). Piper first —
# it is the default engine; edge voices are cloud and fall back to Piper
# on network errors.
CURATED_VOICES: tuple[VoiceOption, ...] = (
    VoiceOption("ru_RU-irina-medium", "Ирина (Piper, RU, локально)", "piper", True),
    VoiceOption("ru_RU-denis-medium", "Денис (Piper, RU, локально)", "piper"),
    VoiceOption("en_US-lessac-medium", "Lessac (Piper, EN, локально)", "piper"),
    VoiceOption("ru-RU-SvetlanaNeural", "Светлана (Edge, RU, облако)", "edge"),
    VoiceOption("ru-RU-DmitryNeural", "Дмитрий (Edge, RU, облако)", "edge"),
    VoiceOption("en-US-AriaNeural", "Aria (Edge, EN, облако)", "edge"),
    VoiceOption("en-US-GuyNeural", "Guy (Edge, EN, облако)", "edge"),
    VoiceOption("af_heart", "Heart (Kokoro, EN, локально)", "kokoro"),
    VoiceOption("am_michael", "Michael (Kokoro, EN, локально)", "kokoro"),
    VoiceOption("jf_alpha", "Alpha (Kokoro, JA, локально)", "kokoro"),
)


def resolve_engine_name(voice_id: str) -> str:
    """Map a voice id to its engine; unknown voices default to Piper."""
    if voice_id.startswith("silero_ru_"):
        from lindoma.tts.silero_engine import SILERO_VOICE_IDS

        if voice_id not in SILERO_VOICE_IDS:
            raise ValueError(f"Неизвестный голос Silero: {voice_id}")
        return "silero"
    for option in CURATED_VOICES:
        if option.id == voice_id:
            return option.engine
    return "piper"


def _display_name(voice_id: str, engine: str) -> str:
    """Human-readable voice name from a voice id (Piper/Edge conventions)."""
    if engine == "edge":
        stem = voice_id.rsplit("-", 1)[-1].removesuffix("Neural")
        return stem.replace("-", " ").replace("_", " ").strip() or voice_id
    # Piper: <lang>_<region>-<name>-<quality>
    if "-" in voice_id:
        parts = voice_id.split("-")
        if len(parts) >= 2:
            return parts[1].replace("_", " ").strip() or voice_id
    return voice_id.replace("_", " ").strip()


_EDGE_VOICE_IDS: set[str] | None = None
_INDEX_META: dict[str, Any] | None = None


def _edge_voice_ids() -> set[str]:
    """Cached set of every Edge voice id in the bundled index (no network)."""
    global _EDGE_VOICE_IDS
    if _EDGE_VOICE_IDS is None:
        ids: set[str] = set()
        try:
            from lindoma.voices.index import load_voice_index

            for meta in load_voice_index():
                if getattr(meta, "engine", "") == "edge":
                    vid = getattr(meta, "voice_id", "")
                    if vid:
                        ids.add(vid)
        except Exception:  # noqa: BLE001 - index is optional at runtime
            pass
        _EDGE_VOICE_IDS = ids
    return _EDGE_VOICE_IDS


def _index_meta_by_id() -> dict[str, Any]:
    """Cached ``voice_id -> VoiceMetadata`` map from the bundled index."""
    global _INDEX_META
    if _INDEX_META is None:
        mapping: dict[str, Any] = {}
        try:
            from lindoma.voices.index import load_voice_index

            for meta in load_voice_index():
                vid = getattr(meta, "voice_id", "")
                if vid:
                    mapping[vid] = meta
        except Exception:  # noqa: BLE001 - index is optional at runtime
            pass
        _INDEX_META = mapping
    return _INDEX_META


def play_wav(
    wav_bytes: bytes,
    volume: float = 1.0,
    device: str | int | None = None,
    device_index: int | None = None,
    *,
    cancel: threading.Event | None = None,
    live_volume: Callable[[], float] | None = None,
    strict_device: bool = False,
) -> None:
    """Decode WAV bytes and play them on ``device``/``device_index`` (blocking).

    Playback goes through :class:`sounddevice.OutputStream` so the target is
    explicit (step 10). ``device_index`` (a concrete output index) takes
    precedence over ``device`` (a name); both default to ``None`` = system
    default. If the chosen device is unavailable the call falls back to the
    system default instead of failing (the step A1 fallback, now in the player).
    """
    import sounddevice as sd
    import soundfile as sf

    data, sample_rate = sf.read(io.BytesIO(wav_bytes), dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    if volume != 1.0:
        data = data * volume
    target = device_index if device_index is not None else device
    _write_to_device(
        sd,
        data,
        sample_rate,
        target,
        cancel=cancel,
        live_volume=live_volume,
        strict_device=strict_device,
    )


# The default buffer (about 35 ms) runs dry while synthesis keeps the CPU busy,
# which is heard as crackling.
PLAYBACK_LATENCY_S = 0.2
# Some backends drop the buffered end of a stream when it stops, so push the
# speech out with silence that is slightly longer than the buffer.
_TAIL_SILENCE_S = PLAYBACK_LATENCY_S + 0.05


def _write_to_device(
    sd: Any,
    data: Any,
    sample_rate: int,
    target: str | int | None,
    *,
    cancel: threading.Event | None = None,
    live_volume: Callable[[], float] | None = None,
    strict_device: bool = False,
) -> None:
    """Write ``data`` to an OutputStream on ``target``; fall back to default.

    ``target`` is a device index/name or ``None`` (system default). When a
    concrete device is requested but unavailable, playback retries on the
    system default so a vanished device never silences the stream silently.
    """
    import numpy as np

    def write(device):
        if cancel is not None and cancel.is_set():
            raise _StageStopped("playback stopped")
        with sd.OutputStream(
            samplerate=sample_rate, channels=1, device=device, latency=PLAYBACK_LATENCY_S
        ) as stream:
            # Keep each blocking PortAudio write short so Stop can discard
            # queued audio instead of draining the complete utterance.
            chunk = max(1, int(sample_rate * 0.02))
            for start in range(0, len(data), chunk):
                if cancel is not None and cancel.is_set():
                    stream.abort()
                    raise _StageStopped("playback stopped")
                block = data[start : start + chunk]
                gain = live_volume() if live_volume is not None else 1.0
                stream.write(block if gain == 1.0 else block * gain)
            stream.write(np.zeros(int(sample_rate * _TAIL_SILENCE_S), dtype="float32"))
            if cancel is not None and cancel.is_set():
                stream.abort()
                raise _StageStopped("playback stopped")

    try:
        write(target)
    except _StageStopped:
        raise
    except Exception:
        if strict_device or target is None or (cancel is not None and cancel.is_set()):
            raise
        write(None)


DEFAULT_SYNTHESIS_TIMEOUT_S = 10.0
# A cold ONNX model can need a real download, unlike steady-state synthesis.
DEFAULT_MODEL_PREP_TIMEOUT_S = 120.0
_PRIMARY_SLOTS = threading.BoundedSemaphore(4)
_FALLBACK_SLOTS = threading.BoundedSemaphore(2)
_PREPARATION_SLOTS = threading.BoundedSemaphore(2)
_STAGE_LOCK = threading.Lock()
_ACTIVE_ENGINES: set[int] = set()


class Timeout(TimeoutError):
    """A stage exceeded its deadline or is still busy after a previous overrun."""


class _StageStopped(RuntimeError):
    """The controller no longer needs the result of a running stage."""


def _speak_timed(
    fn: Callable[[], Any],
    timeout_s: float,
    *,
    engine: Any = None,
    slots: threading.BoundedSemaphore | None = None,
    cancel: threading.Event | None = None,
    stage: str = "синтез",
) -> Any:
    """Bound live calls and the wait for their result; do not pretend to kill native code.

    A running call keeps its slot until it really exits. Fallback has its own
    capacity, so hanging primary calls cannot prevent local recovery. Do not
    invoke an engine again while a timed-out call may still be mutating it.
    """
    if cancel is not None and cancel.is_set():
        raise _StageStopped
    budget = slots if slots is not None else _PRIMARY_SLOTS
    key = id(engine) if engine is not None else None
    with _STAGE_LOCK:
        if key is not None and key in _ACTIVE_ENGINES:
            raise Timeout(f"{stage}: предыдущая операция ещё выполняется")
        if not budget.acquire(blocking=False):
            raise Timeout(f"{stage}: все рабочие слоты заняты")
        if key is not None:
            _ACTIVE_ENGINES.add(key)

    completed = threading.Event()
    outcome: list[tuple[bool, Any]] = []

    def release() -> None:
        with _STAGE_LOCK:
            if key is not None:
                _ACTIVE_ENGINES.remove(key)
            budget.release()

    def run() -> None:
        try:
            outcome.append((True, fn()))
        except BaseException as exc:
            outcome.append((False, exc))
        finally:
            release()
            completed.set()

    # Avoid ThreadPoolExecutor's exit-time join on a wedged native call.
    worker = threading.Thread(target=run, daemon=True, name="lindoma-bounded-stage")
    try:
        worker.start()
    except BaseException:
        release()
        raise

    deadline = time.monotonic() + timeout_s if timeout_s and timeout_s > 0 else None
    while not completed.is_set():
        if cancel is not None and cancel.is_set():
            raise _StageStopped
        left = None if deadline is None else deadline - time.monotonic()
        if left is not None and left <= 0:
            raise Timeout(f"{stage} дольше {timeout_s:g}s")
        # A normal caller can sleep until the deadline; the controller also
        # checks for Stop on a short cadence while its worker is pending.
        interval = left
        if cancel is not None:
            interval = 0.05 if left is None else min(left, 0.05)
        completed.wait(interval)
    if cancel is not None and cancel.is_set():
        raise _StageStopped
    ok, value = outcome[0]
    if not ok:
        raise value
    return value


def _wait_until_idle(engine: object, timeout_s: float, cancel: threading.Event) -> None:
    """Stop does not end a native call, so the next session can find its engine busy."""
    deadline = time.monotonic() + timeout_s
    while id(engine) in _ACTIVE_ENGINES and time.monotonic() < deadline:
        if cancel.wait(0.05):
            return


def synthesize_with_fallback(
    engine: Any,
    fallback_engine: Any,
    text: str,
    voice_id: str,
    fallback_voice: str = FALLBACK_VOICE,
    timeout_s: float = DEFAULT_SYNTHESIS_TIMEOUT_S,
    *,
    model_prepare_timeout_s: float = DEFAULT_MODEL_PREP_TIMEOUT_S,
    cancel: threading.Event | None = None,
    **speak_kwargs: Any,
) -> tuple[bytes, bool]:
    """Synthesize ``text`` with ``engine``; on a network error fall back once.

    Returns ``(wav_bytes, used_fallback)``. Raises whatever the fallback
    raises if the fallback itself fails, or re-raises the original error
    when no fallback is configured.
    """
    try:
        return _speak_timed(
            lambda: engine.speak(text, voice_id, **speak_kwargs),
            timeout_s,
            engine=engine,
            cancel=cancel,
        ), False
    except NETWORK_ERRORS + (Timeout,):
        # D4: an edge that overruns its deadline counts as a synthesis error
        # and drops to the piper fallback, like a network error.
        if fallback_engine is None or fallback_engine is engine:
            raise
        try:
            if hasattr(fallback_engine, "ensure_voice"):
                _speak_timed(
                    lambda: fallback_engine.ensure_voice(fallback_voice),
                    model_prepare_timeout_s,
                    engine=fallback_engine,
                    slots=_FALLBACK_SLOTS,
                    cancel=cancel,
                    stage="подготовка резервного голоса",
                )
            return _speak_timed(
                lambda: fallback_engine.speak(text, fallback_voice, **speak_kwargs),
                timeout_s,
                engine=fallback_engine,
                slots=_FALLBACK_SLOTS,
                cancel=cancel,
                stage="резервный синтез",
            ), True
        except ModuleNotFoundError as exc:
            # Graceful degrade: the fallback engine's own dependency is missing
            # (e.g. piper-tts not installed). Surface a clear, actionable error
            # instead of a bare ModuleNotFoundError that hides which engine broke.
            raise RuntimeError(
                f"Piper fallback недоступен: {exc}. "
                "Установите пакет piper-tts (pip install piper-tts)."
            ) from exc


@dataclass
class PendingMessage:
    """One queued chat message as the worker and the queue panel see it.

    Mirrors the attribute shape :class:`lindoma.ui.queue_panel.QueueCard`
    expects (``user``/``message``/``platform`` plus the role flags) so the
    panel can render the controller's pending queue directly.
    """

    user: str
    message: str
    platform: str = "twitch"
    is_subscriber: bool = False
    is_vip: bool = False
    is_mod: bool = False
    message_id: str = ""


# user, text, message id, receive time; None ends the worker
_QueueItem = tuple[str, str, str, float] | None


class _Speech(NamedTuple):
    wav: bytes
    fell_back: bool
    synth_ms: float


class _SpeechAhead:
    """One synthesis at a time: an engine must not be called while it is busy."""

    def __init__(self, synthesize: Callable[[str], _Speech]) -> None:
        self._synthesize = synthesize
        self._message_id = ""
        self._task: asyncio.Task[_Speech] | None = None

    def prepare(self, message_id: str, text: str) -> asyncio.Task[_Speech]:
        if self._task is None:
            self._message_id = message_id
            self._task = asyncio.create_task(asyncio.to_thread(self._synthesize, text))
        return self._task

    async def take(self, message_id: str, text: str) -> _Speech:
        if self._message_id != message_id:
            await self.discard()
        try:
            return await self.prepare(message_id, text)
        finally:
            self._task = None

    async def discard(self) -> None:
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None


class SimpleModeController:
    """Drives the simple mode: one chat channel -> one voice -> audio out.

    Thread model: ``start()`` spawns a daemon thread running its own asyncio
    loop; ``stop()`` is safe from any thread (it schedules the stop on the
    loop and joins the thread). Status is pushed to ``on_status(text, kind)``
    where kind is one of ``info`` / ``error`` / ``playing`` / ``stopped``.
    """

    def __init__(
        self,
        *,
        engines: dict[str, Any] | None = None,
        fallback_engine: Any = None,
        listener_factory: Callable[[], Any] | None = None,
        player: Callable[..., None] | None = None,
        on_status: Callable[[str, str], None] | None = None,
        max_messages: int = 0,
        max_text: int = MAX_TEXT,
        queue_size: int = QUEUE_SIZE,
        max_consecutive_failures: int = MAX_CONSECUTIVE_FAILURES,
        join_timeout: float = 15.0,
        reconnect_delay: float = 2.0,
        list_devices: Callable[[], Any] | None = None,
        filter_settings: FilterSettings | None = None,
        synthesis_timeout_s: float | None = None,
        clock: Callable[[], float] | None = None,
        platform: str = "twitch",
        model_prepare_timeout_s: float = DEFAULT_MODEL_PREP_TIMEOUT_S,
    ) -> None:
        self._engines = dict(engines) if engines else {}
        self._fallback_engine: Any = fallback_engine
        self._listener_factory = listener_factory
        self.strict_device = False  # GUI opts in for an explicitly selected route.
        self._player = player or play_wav
        self.on_status = on_status
        self._max_messages = max_messages
        self._max_text = max_text
        self._queue_size = queue_size
        self._max_consecutive_failures = max_consecutive_failures
        # G4: consecutive synthesis/playback failures within one active run.
        self._consecutive_failures = 0
        self._join_timeout = join_timeout
        self._reconnect_delay = reconnect_delay
        self._list_devices = list_devices or audio_devices.list_output_devices
        self._filter_settings = filter_settings
        # D4: a deadline on every synthesis call; None means "read the setting"
        # (synthesis_timeout_s in settings.json, default 10 s).
        self._synthesis_timeout_s = (
            synthesis_timeout_s if synthesis_timeout_s is not None else load_synthesis_timeout_s()
        )
        self._model_prepare_timeout_s = model_prepare_timeout_s
        self._clock = clock
        self._platform = (platform or "twitch").lower()
        # Structured event log for this controller; the level is read from the
        # environment and the destination from apply_user_paths().
        self._log = get_logger("runtime")
        self._run_started_at: float | None = None
        self._current_channel: str = ""
        # Per-run message-hygiene filter (recreated in _run to reset cooldown).
        self._filter = MessageFilter(settings=self._filter_settings, clock=self._clock)

        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread_stop = threading.Event()
        self._asyncio_stop: asyncio.Event | None = None
        self._queue: asyncio.Queue | None = None
        self._engine_name = "piper"
        self._voice_id = DEFAULT_VOICE
        self._volume = 1.0
        self._device: str | int | None = None
        self._played = 0
        self._error: BaseException | None = None
        # Set by stop() so session_stopped can tell "user stopped" from
        # "the work finished on its own" without guessing.
        self._stop_requested = False
        # Messages skipped because synthesis/playback failed; reported by
        # system_health and reset per session.
        self._dropped = 0
        # Per-reason drop counters (queue_full|filter|cooldown) - D1: every drop
        # is logged AND counted, so 'received' can be reconciled from the log.
        self._dropped_by_reason: dict[str, int] = {}
        # message_id: monotonic per-session counter, joined through every
        # synthesis_*/playback_*/message_dropped event so accounting can be
        # per-message, not just per-count.
        self._session_id = uuid.uuid4().hex[:8]
        self._msg_seq = 0
        self._last_message_at: float | None = None
        self._idle_emitted = False
        # Queue control (slice 1): pause holds the worker BETWEEN messages,
        # skip drops the next queued message without interrupting playback.
        self._paused = threading.Event()
        # Time spent paused does not count towards a message's age.
        self._pause_lock = threading.Lock()
        self._pause_started: float | None = None
        self._paused_total = 0.0
        self._skip_lock = threading.Lock()
        self._skip_count = 0
        self._pending: dict[str, PendingMessage] = {}
        self._pending_lock = threading.Lock()
        self._active_message_id: str | None = None
        self._inflight_message: PendingMessage | None = None

    # -- public API ---------------------------------------------------------

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    @property
    def played(self) -> int:
        return self._played

    @property
    def active_message_id(self) -> str | None:
        """ID currently in playback; synthesis or a paused queue is not playback."""
        with self._pending_lock:
            return self._active_message_id

    @property
    def inflight_message(self) -> PendingMessage | None:
        """Current synthesis/playback item, even if the waiting queue was cleared."""
        with self._pending_lock:
            return self._inflight_message

    def skip_waiting(self, message_id: str) -> bool:
        """Remove exactly the displayed waiting item; never reserve a future skip."""
        with self._pending_lock:
            if self._inflight_message and self._inflight_message.message_id == message_id:
                return False
            return self._pending.pop(message_id, None) is not None

    def _claim_pending(self, message_id: str) -> bool:
        with self._pending_lock:
            self._inflight_message = self._pending.get(message_id)
            return self._inflight_message is not None

    @property
    def volume(self) -> float:
        return self._volume

    @property
    def paused(self) -> bool:
        """True while the worker is held between messages."""
        return self._paused.is_set()

    @property
    def pending_messages(self) -> list[PendingMessage]:
        """Snapshot in enqueue order; may include the current utterance."""
        with self._pending_lock:
            return list(self._pending.values())

    @property
    def error(self) -> BaseException | None:
        return self._error

    def list_voices(self) -> list[VoiceOption]:
        """Offline voice catalog: Edge, installed Piper and Kokoro from the index."""
        options: list[VoiceOption] = []
        seen: set[str] = set()
        meta_by_id = _index_meta_by_id()
        edge_ids = set(_edge_voice_ids())
        live = {}
        registry = getattr(self, "_voice_registry", None)
        if registry is not None:
            from lindoma.voices.model import VoiceSource

            for voice in registry.get_voices_by_source(VoiceSource.EDGE):
                edge_ids.add(voice.id)
                live[voice.id] = voice
        self._session_edge_ids = edge_ids
        for voice_id in sorted(edge_ids):
            seen.add(voice_id)
            meta = live.get(voice_id) or meta_by_id.get(voice_id)
            language = getattr(meta, "language", "") if meta is not None else ""
            name = _display_name(voice_id, "edge")
            label = f"{name} (Edge, {language}, облако)" if language else f"{name} (Edge, облако)"
            options.append(VoiceOption(id=voice_id, label=label, engine="edge"))
        for voice_id in installed_piper_voices():
            if voice_id in seen:
                continue
            seen.add(voice_id)
            meta = meta_by_id.get(voice_id)
            language = getattr(meta, "language", "") if meta is not None else ""
            name = _display_name(voice_id, "piper")
            label = (
                f"{name} (Piper, {language}, локально)" if language else f"{name} (Piper, локально)"
            )
            options.append(VoiceOption(id=voice_id, label=label, engine="piper"))
        try:
            from lindoma.tts.silero_engine import SILERO_VOICE_IDS, SileroEngine

            silero_ids = SILERO_VOICE_IDS if SileroEngine().is_ready() else ()
        except ImportError:
            silero_ids = ()
        for voice_id in silero_ids:
            options.append(
                VoiceOption(
                    voice_id,
                    f"{voice_id.removeprefix('silero_ru_').title()} (Silero, RU, локально)",
                    "silero",
                )
            )
        try:
            kokoro = self._engines.get("kokoro") or _default_engine("kokoro")
            if not kokoro.is_ready():
                return options  # The separate catalog offers installation.
        except (ImportError, OSError):
            return options
        for voice_id, meta in sorted(meta_by_id.items()):
            if voice_id in seen or getattr(meta, "engine", "") != "kokoro":
                continue
            seen.add(voice_id)
            language = getattr(meta, "language", "")
            name = _display_name(voice_id, "kokoro")
            label = (
                f"{name} (Kokoro, {language}, локально)"
                if language
                else f"{name} (Kokoro, локально)"
            )
            options.append(VoiceOption(id=voice_id, label=label, engine="kokoro"))
        return options

    def set_voice_registry(self, registry) -> None:
        """Share the desktop library's local Edge snapshot without a network call."""
        self._voice_registry = registry

    def set_volume(self, volume: float) -> None:
        """Set playback volume, clamped to 0.0..1.0."""
        self._volume = max(0.0, min(1.0, float(volume)))

    def set_device(self, device: str | int | None) -> None:
        """Set the output device for subsequent playback (None = system default).

        Accepts a device name or a concrete device index; ``start()`` resolves a
        name to an index against the enumerated outputs before playback.
        """
        if device is None:
            self._device = None
        elif isinstance(device, int):
            self._device = device
        else:
            self._device = device.strip() or None

    def pause(self) -> None:
        """Hold the worker between messages: the next one is not started.

        The current message finishes first; everything behind it
        waits until :meth:`resume` is called.
        """
        with self._pause_lock:
            if self._pause_started is None:
                self._pause_started = time.perf_counter()
            self._paused.set()
        self._emit("Пауза: следующее сообщение не будет запущено", "paused")

    def resume(self) -> None:
        """Release the worker held by :meth:`pause`."""
        with self._pause_lock:
            if self._pause_started is not None:
                self._paused_total += time.perf_counter() - self._pause_started
                self._pause_started = None
            self._paused.clear()
        self._emit("Возобновлено", "playing" if self.active_message_id else "idle")

    def _active_time(self) -> float:
        """Monotonic clock that stands still while the queue is paused."""
        with self._pause_lock:
            now = time.perf_counter() if self._pause_started is None else self._pause_started
            return now - self._paused_total

    def skip(self) -> None:
        """Drop the next queued message; current playback is not interrupted.

        The drop happens at the next dequeue, so a skip pressed while the
        queue is still empty consumes the first message that arrives.
        """
        with self._skip_lock:
            self._skip_count += 1

    def clear(self) -> None:
        """Drop awaiting work; do not interrupt synthesis or playback already started."""
        loop, queue = self._loop, self._queue
        if loop is not None and loop.is_running() and queue is not None:
            try:
                loop.call_soon_threadsafe(self._clear_queue, queue)
                return
            except RuntimeError:
                pass  # The session ended while scheduling.
        with self._pending_lock:
            self._pending.clear()

    def voice_tuning(self, voice_id: str) -> VoiceTuning:
        """Return the persisted per-voice volume/speed for ``voice_id``."""
        return get_voice_tuning(voice_id)

    def set_voice_tuning(self, voice_id: str, volume: float, speed: float) -> VoiceTuning:
        """Persist per-voice volume/speed; applied at the next synth/play."""
        return save_voice_tuning(voice_id, volume, speed)

    def start(
        self,
        channel: str,
        voice_id: str = DEFAULT_VOICE,
        device: str | None = None,
        *,
        platform: str | None = None,
    ) -> None:
        """Start the pipeline in a background thread. Raises on bad input.

        ``device`` is the output device name (or None for the system default);
        it is resolved against the enumerated outputs and forwarded to every
        :func:`sounddevice.play` call (step A1).
        """
        channel = (channel or "").lstrip("#").strip()
        if not channel:
            raise ValueError("Channel is empty")
        if self.running:
            raise RuntimeError("Simple mode is already running")

        if platform is not None:
            self._platform = platform.lower()
        self._stop_requested = False
        self._thread_stop.clear()
        self._error = None
        # G4: the consecutive-failure counter lives within one active session.
        self._consecutive_failures = 0
        self._played = 0
        self._dropped = 0
        with self._pause_lock:
            self._pause_started = None
            self._paused_total = 0.0
            self._paused.clear()
        with self._skip_lock:
            self._skip_count = 0
        with self._pending_lock:
            self._pending.clear()
        self._voice_id = voice_id
        self._engine_name = self._resolve_engine(voice_id)
        self._device = self._resolve_output_device(device)

        if "piper" not in self._engines:
            self._engines["piper"] = _default_engine("piper")
        if self._engine_name == "edge" and "edge" not in self._engines:
            self._engines["edge"] = _default_engine("edge")
        if self._engine_name == "kokoro":
            if "kokoro" not in self._engines:
                self._engines["kokoro"] = _default_engine("kokoro")
            ready = getattr(self._engines["kokoro"], "is_ready", None)
            if callable(ready) and not ready():
                raise ValueError("Установите общий пакет Kokoro в каталоге голосов.")
        if self._engine_name == "silero":
            if "silero" not in self._engines:
                self._engines["silero"] = _default_engine("silero")
            self._engines["silero"].ensure_voice(voice_id)
        if self._fallback_engine is None:
            self._fallback_engine = self._engines["piper"]

        self._emit(f"Запуск: #{channel}, голос {voice_id}", "info")
        self._thread = threading.Thread(
            target=self._thread_main,
            args=(channel, voice_id),
            name="lindoma-simple-mode",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float | None = None) -> None:
        """Request stop and wait up to the timeout; running stays true while draining."""
        self._stop_requested = True
        self._thread_stop.set()
        if self._engine_name == "silero" and "silero" in self._engines:
            self._engines["silero"].cancel()
        loop = self._loop
        if loop is not None:
            try:
                loop.call_soon_threadsafe(self._request_stop)
            except RuntimeError:
                pass  # loop already closed — the thread is finishing anyway
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout if timeout is not None else self._join_timeout)

    def wait(self, timeout: float | None = None) -> BaseException | None:
        """Join the run thread; returns the fatal error, if any."""
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        return self._error

    # -- internals ----------------------------------------------------------

    def _emit(self, text: str, kind: str) -> None:
        callback = self.on_status
        if callback is None:
            return
        try:
            callback(text, kind)
        except Exception:
            pass

    def _resolve_output_device(self, device: str | None) -> str | int | None:
        """Validate the selected output device; fall back to default if it vanished.

        A non-empty device name that is no longer among the enumerated outputs
        triggers a status warning and a fallback to the system default (``None``).
        When the device is found it is resolved to a concrete device index, so
        :func:`sounddevice.play` stays unambiguous even though the same physical
        device is enumerated under several host APIs. If enumeration is
        unavailable (no sounddevice / no devices), the selection is kept as-is
        and any playback error surfaces through the worker.
        """
        name = (device or "").strip() or None
        if name is None:
            return None
        try:
            devices = self._list_devices()
        except Exception:
            devices = []
        if not devices:
            return name  # cannot verify — keep the selection
        available = [d.name for d in devices]
        resolved, found = audio_devices.resolve_device(name, available)
        if not found:
            if self.strict_device:
                raise ValueError(f"Устройство «{name}» недоступно. Выберите другой выход.")
            self._emit(f"Устройство «{name}» пропало — воспроизвожу на default", "error")
            return None
        index = audio_devices.resolve_device_index(name, devices)
        return index if index is not None else resolved

    def _resolve_engine(self, voice_id: str) -> str:
        """Resolve a voice id to its engine without touching the network.

        Prefer curated options, installed Piper models and the local index.
        Older installs without an index can still resolve known Kokoro voices.
        """
        if voice_id.startswith("silero_ru_"):
            return resolve_engine_name(voice_id)
        for option in CURATED_VOICES:
            if option.id == voice_id:
                return option.engine
        if is_voice_installed(voice_id):
            return "piper"
        if voice_id in getattr(self, "_session_edge_ids", ()) or voice_id in _edge_voice_ids():
            return "edge"
        meta = _index_meta_by_id().get(voice_id)
        if getattr(meta, "engine", "") == "kokoro":
            return "kokoro"
        from lindoma.tts.kokoro_engine import KOKORO_VOICE_IDS

        if voice_id in KOKORO_VOICE_IDS:
            return "kokoro"
        return resolve_engine_name(voice_id)

    def _play_current(self, wav: bytes) -> None:
        """Invoke the injected player, forwarding the selected output device.

        Players that accept a third ``device`` argument (the default
        :func:`play_wav`) receive it; legacy two-argument players are called
        without it so existing injections keep working.
        """
        player = self._player
        try:
            params = list(inspect.signature(player).parameters.values())
        except (TypeError, ValueError):
            params = []
        wants_device = len(params) >= 3 or any(
            p.kind is inspect.Parameter.VAR_POSITIONAL or p.kind is inspect.Parameter.VAR_KEYWORD
            for p in params
        )
        # Per-voice volume multiplies the master volume (slice 1).
        voice_gain = get_voice_tuning(self._voice_id).volume
        volume = self._volume * voice_gain
        if self._thread_stop.is_set():
            raise _StageStopped("playback stopped")
        if player is play_wav:
            player(
                wav,
                voice_gain,
                self._device,
                cancel=self._thread_stop,
                live_volume=lambda: self._volume,
                strict_device=self.strict_device,
            )
        elif wants_device:
            player(wav, volume, self._device)
        else:
            player(wav, volume)

    def _has_pending(self, message_id: str) -> bool:
        with self._pending_lock:
            return message_id in self._pending

    def _add_pending(self, message_id: str, user: str, text: str) -> None:
        with self._pending_lock:
            self._pending[message_id] = PendingMessage(
                user=user, message=text, platform=self._platform, message_id=message_id
            )

    def _drop_pending(self, message_id: str) -> None:
        with self._pending_lock:
            self._pending.pop(message_id, None)
            if self._inflight_message and self._inflight_message.message_id == message_id:
                self._inflight_message = None

    def _take_skip(self) -> bool:
        """Consume one pending skip request (True when the next message drops)."""
        with self._skip_lock:
            if self._skip_count > 0:
                self._skip_count -= 1
                return True
            return False

    def _clear_queue(self, queue: asyncio.Queue) -> None:
        """Publish the clear on the owner loop, including the item held by a paused worker."""
        if self._queue is not queue:
            return
        with self._pending_lock:
            self._pending.clear()
        while True:
            try:
                item = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            if item is None:
                # A stop and a clear can be requested together.
                queue.put_nowait(None)
                return

    def _stop_reason(self) -> str:
        """Why the session ended — for the session_stopped event."""
        if self._error is not None:
            return "error"
        if self._stop_requested:
            return "user"
        return "completed"

    def _request_stop(self) -> None:
        stop = self._asyncio_stop
        if stop is not None and not stop.is_set():
            stop.set()
        queue = self._queue
        if queue is not None:
            try:
                queue.put_nowait(None)
            except asyncio.QueueFull:
                pass

    def _record_failure(self, exc: BaseException, what: str) -> bool:
        """G4: count one consecutive synthesis/playback failure.

        Returns ``True`` when the stream must stop (N consecutive failures).
        The counter lives within one active session - it is reset on ``start()``.
        A skipped message is NOT a success, so it never resets the counter; only
        a full synth+play success does (in ``_worker``).
        """
        self._consecutive_failures += 1
        # Counted by system_health as "processed but dropped"; reset per session.
        self._dropped += 1
        limit = self._max_consecutive_failures
        if limit and self._consecutive_failures >= limit:
            self._error = exc
            self._emit(
                f"Сбоев подряд: {self._consecutive_failures} из {limit} ({what}) — "
                "останавливаю озвучку",
                "error",
            )
            self._request_stop()
            return True
        return False

    def _thread_main(self, channel: str, voice_id: str) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        self._speech = _SpeechAhead(self._synthesize_timed)
        try:
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self._run(channel, voice_id))
        except BaseException as exc:  # noqa: BLE001 — surfaced via .error
            self._error = exc
        finally:
            self._loop = None
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            finally:
                asyncio.set_event_loop(None)
                loop.close()
                with self._pending_lock:
                    self._pending.clear()
                    self._active_message_id = None
                    self._inflight_message = None
                self._queue = self._asyncio_stop = None
                self._emit("Остановлено", "stopped")
                if self._error is not None:
                    self._emit(f"Ошибка: {self._error}", "error")

    async def _run(self, channel: str, voice_id: str) -> None:
        if self._thread_stop.is_set():
            return
        self._run_started_at = time.perf_counter()
        self._current_channel = channel
        self._log.session_started(
            channel=channel, voice=voice_id, platform=self._platform, reason="start"
        )
        stop = asyncio.Event()
        self._asyncio_stop = stop
        queue: asyncio.Queue = asyncio.Queue(maxsize=self._queue_size)
        self._queue = queue
        # Fresh filter per run so the per-user cooldown starts empty.
        self._filter = MessageFilter(settings=self._filter_settings, clock=self._clock)

        listener = (
            self._listener_factory()
            if self._listener_factory
            else _default_listener(self._platform)
        )
        listener.set_event_listener(ChatEventListener(on_message=self._make_handler(queue)))

        worker_task = asyncio.create_task(self._worker(queue, voice_id, stop))
        supervise_task = asyncio.create_task(self._supervise(listener, channel, stop))
        health_task = asyncio.create_task(self._health_loop(queue, stop))
        try:
            done, _pending = await asyncio.wait(
                {worker_task, supervise_task}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in done:
                exc = task.exception()
                if exc is not None:
                    self._error = exc
                    raise exc
        finally:
            # Release any default-executor thread waiting on bounded daemon
            # work, even if a listener failure (rather than Stop) ended the run.
            self._thread_stop.set()
            if self._engine_name == "silero":
                self._engines["silero"].close()
            self._request_stop()
            for task in (worker_task, supervise_task, health_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(worker_task, supervise_task, health_task, return_exceptions=True)
            await self._speech.discard()
            try:
                await listener.disconnect()
            except Exception:
                pass
            self._log.session_stopped(
                channel=channel,
                voice=voice_id,
                platform=self._platform,
                reason=self._stop_reason(),
                played=self._played,
            )

    async def _health_loop(self, queue: asyncio.Queue, stop: asyncio.Event) -> None:
        """Emit ``system_health`` every 60 s for long E2E runs.

        psutil is a hard dependency, but the import stays inside the loop so a
        broken build (or a test that stubs it out) can never stop the stream.
        """
        interval = 60.0
        while True:
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
                return
            except TimeoutError:
                pass
            try:
                import psutil

                proc = psutil.Process()
                memory_mb = proc.memory_info().rss / (1024 * 1024)
                cpu_percent = proc.cpu_percent(interval=None)
            except Exception:  # noqa: BLE001 - health is best-effort
                memory_mb, cpu_percent = 0.0, 0.0
            self._log.system_health(
                memory_mb=memory_mb,
                cpu_percent=cpu_percent,
                queue_size=queue.qsize(),
                messages_processed=self._played + self._failure_count(),
                uptime_s=monotonic_ms(self._run_started_at or time.perf_counter()) / 1000.0,
                dropped_by_reason=dict(self._dropped_by_reason),
            )
            # R1: a gap in chat_message_received must be explainable from the log.
            if self._last_message_at is not None and not self._idle_emitted:
                silent = time.perf_counter() - self._last_message_at
                if silent >= 120.0:
                    self._idle_emitted = True
                    self._log.chat_idle(self._current_channel or "?", silent)

    def _failure_count(self) -> int:
        """Messages dropped by a synth/play failure — part of 'processed'."""
        return getattr(self, "_dropped", 0)

    def _note_drop(
        self,
        reason: str,
        user: str,
        text: str,
        queue_size: int | None = None,
        message_id: str | None = None,
    ) -> None:
        """D1: count and log one dropped message. Never raises."""
        self._dropped_by_reason[reason] = self._dropped_by_reason.get(reason, 0) + 1
        try:
            self._log.message_dropped(
                reason=reason,
                user=user,
                text=text,
                queue_size=queue_size,
                message_id=message_id,
            )
        except Exception:  # noqa: BLE001
            pass

    def _make_handler(self, queue: asyncio.Queue) -> Callable:
        session_queue = self._queue is queue

        def put(user: str, text: str) -> None:
            if session_queue and (self._queue is not queue or self._thread_stop.is_set()):
                return
            self._msg_seq += 1
            msg_id = f"{self._session_id}:{self._msg_seq}"
            received_at = self._active_time()
            if queue.full():
                try:
                    dropped = queue.get_nowait()  # drop oldest
                except asyncio.QueueEmpty:
                    dropped = None
                if dropped is not None:
                    self._note_drop(
                        "queue_full",
                        dropped[0],
                        dropped[1],
                        queue.qsize(),
                        message_id=dropped[2],
                    )
                    self._drop_pending(dropped[2])
            queue.put_nowait((user, text, msg_id, received_at))
            self._add_pending(msg_id, user, text)
            self._prepare_next()
            # Queue size AFTER the put: it is the backlog a monitor cares about.
            self._log.chat_message_received(
                platform=self._platform,
                channel=self._current_channel,
                user=user,
                text=text,
                queue_size=queue.qsize(),
                message_id=msg_id,
            )
            self._last_message_at = time.perf_counter()
            self._idle_emitted = False

        def handler(msg) -> None:
            if session_queue and (self._queue is not queue or self._thread_stop.is_set()):
                return
            text = clamp_text(msg.message, self._max_text)
            if not text:
                return
            user = msg.user
            # Message hygiene (step A2): filters run BEFORE the queue, so junk
            # and spam never reach the TTS worker.
            decision = self._filter.check(user, text)
            if decision.action == "skip":
                self._note_drop("filter", user, text)
                self._emit(f"отфильтровано ({decision.reason}): {user}: {text}", "info")
                return
            self._filter.mark_seen(user)
            text = decision.text
            # The chat listener fires from its own thread; the queue belongs to
            # the controller's loop, so marshal the put onto that loop.
            loop = self._loop
            if loop is not None and loop.is_running():
                try:
                    loop.call_soon_threadsafe(put, user, text)
                    return
                except RuntimeError:
                    pass
            if not session_queue:  # standalone handler (no owning event loop)
                put(user, text)

        return handler

    def _prepare_next(self) -> None:
        # Without an active playback the worker may be loading the voice on this engine.
        last = self._max_messages and self._played + 1 >= self._max_messages
        if last or self.paused or self._skip_count or self.active_message_id is None:
            return
        for message in self.pending_messages:
            if message.message_id != self.active_message_id:
                self._speech.prepare(message.message_id, message.message)
                return

    def _report_synthesis(self, voice_id: str, message_id: str, speech: _Speech) -> None:
        if speech.fell_back:
            self._emit("Сеть недоступна — переключаюсь на Piper (fallback)", "error")
        self._log.synthesis_completed(
            engine="piper" if speech.fell_back else self._engine_name,
            voice_id=voice_id,
            duration_ms=speech.synth_ms,
            audio_bytes=len(speech.wav),
            fallback=speech.fell_back,
            message_id=message_id,
        )
        self._emit(f"Синтез {speech.synth_ms / 1000:.1f}s ({len(speech.wav)} байт)", "info")

    async def _worker(self, queue: asyncio.Queue, voice_id: str, stop: asyncio.Event) -> int:
        engine = self._engines[self._engine_name]
        played = 0
        await asyncio.to_thread(
            _wait_until_idle, engine, self._synthesis_timeout_s, self._thread_stop
        )
        if hasattr(engine, "ensure_voice"):
            self._emit(f"Загрузка голоса {voice_id}…", "info")
            t0 = time.perf_counter()
            try:
                await asyncio.to_thread(
                    _speak_timed,
                    lambda: engine.ensure_voice(voice_id),
                    self._model_prepare_timeout_s,
                    engine=engine,
                    slots=_PREPARATION_SLOTS,
                    cancel=self._thread_stop,
                    stage="подготовка голоса",
                )
            except _StageStopped:
                return played
            self._emit(f"Голос готов: {voice_id} ({time.perf_counter() - t0:.1f}s)", "info")
        else:
            self._emit(f"Голос {voice_id} (Edge TTS, облачный)", "info")

        while not stop.is_set():
            if self._max_messages and played >= self._max_messages:
                break
            item = cast("_QueueItem", await queue.get())
            if item is None:
                break
            user, text, msg_id, received_at = item
            # A prefetched item is still queued while paused, not in flight.
            # Clearing the ordered snapshot therefore invalidates its ID too.
            while (
                self._paused.is_set()
                and self._has_pending(msg_id)
                and not stop.is_set()
                and not self._thread_stop.is_set()
            ):
                await asyncio.sleep(0.1)
            if stop.is_set() or self._thread_stop.is_set():
                self._drop_pending(msg_id)
                break
            if not self._has_pending(msg_id):
                continue
            # A deliberate pause must not expire the messages it is holding.
            age_s = self._active_time() - received_at
            max_age = self._filter.settings.max_message_age_s
            if age_s > max_age:
                self._note_drop("stale", user, text, queue.qsize(), message_id=msg_id)
                self._drop_pending(msg_id)
                self._emit(f"⏱ устарело ({age_s:.1f}s > {max_age:.0f}s): {user}", "info")
                continue
            # Skip drops the next queued message; playback already under way
            # is never interrupted by it.
            if self._take_skip():
                self._drop_pending(msg_id)
                self._emit(f"⏭ пропущено: {user}: {text}", "info")
                continue
            if not self._claim_pending(msg_id):
                continue
            self._emit(f"{user}: {text}", "info")
            self._log.synthesis_started(
                engine=self._engine_name, voice_id=voice_id, message_id=msg_id
            )
            try:
                speech = await self._speech.take(msg_id, text)
            except _StageStopped:
                self._drop_pending(msg_id)
                break
            except Exception as exc:
                # G4: a synthesis error skips THIS message and the worker keeps
                # going; only N consecutive failures stop the stream.
                self._log.synthesis_failed(
                    error_type=type(exc).__name__,
                    fallback_to=getattr(self._fallback_engine, "name", None)
                    if self._engine_name == "edge"
                    else None,
                    engine=self._engine_name,
                    message_id=msg_id,
                )
                self._emit(f"Синтез не удался: {exc}", "error")
                self._drop_pending(msg_id)
                if self._record_failure(exc, "синтез"):
                    break
                continue
            self._report_synthesis(voice_id, msg_id, speech)
            t_play = time.perf_counter()
            self._log.playback_started(
                device=self._device, fallback=speech.fell_back, message_id=msg_id
            )
            try:
                with self._pending_lock:
                    self._active_message_id = msg_id
                self._emit(f"▶ {user}: {text}", "playing")
                self._prepare_next()
                playback = asyncio.create_task(asyncio.to_thread(self._play_current, speech.wav))
                try:
                    # Cancelling to_thread alone does not stop its native thread.
                    await asyncio.shield(playback)
                except asyncio.CancelledError:
                    # Keep session ownership until even a legacy injected player
                    # has actually returned; start() cannot overlap two players.
                    await asyncio.gather(playback, return_exceptions=True)
                    raise
                finally:
                    with self._pending_lock:
                        self._active_message_id = None
            except _StageStopped:
                self._drop_pending(msg_id)
                break
            except Exception as exc:
                # G4: a playback error also skips the message and continues. The
                # player already retries on the default device (step A1), so no
                # second retry is added here — the failure just feeds the counter.
                self._log.playback_failed(
                    error_type=type(exc).__name__,
                    device=self._device,
                    fallback=speech.fell_back,
                    message_id=msg_id,
                )
                self._emit(f"Воспроизведение не удалось: {exc}", "error")
                self._drop_pending(msg_id)
                if self._record_failure(exc, "воспроизведение"):
                    break
                continue
            self._log.playback_completed(
                duration_ms=monotonic_ms(t_play),
                device=self._device,
                fallback=speech.fell_back,
                message_id=msg_id,
            )
            played += 1
            self._played = played
            # G4: a successful synth+play resets the consecutive-failure counter.
            self._consecutive_failures = 0
            self._drop_pending(msg_id)
            self._emit(
                "Пауза" if self.paused else "Ожидаю сообщение", "paused" if self.paused else "idle"
            )

        self._played = played
        if self._max_messages and played >= self._max_messages:
            self._emit(f"Готово: озвучено {played} сообщений", "info")
            self._request_stop()
        return played

    def _synthesize(self, text: str, voice_id: str) -> tuple[bytes, bool]:
        """Synthesize in the worker thread, falling back to Piper on network error.

        G4: the fallback is PER-MESSAGE - every message probes the primary engine
        first, so a recovered Edge is picked up again on the next message. The
        re-probe neither loses nor duplicates the message: it is synthesized
        exactly once, on whichever engine succeeds.
        """
        speak_kwargs = self._speak_kwargs(voice_id)
        engine = self._engines[self._engine_name]
        if self._engine_name == "silero":
            # Never reroute a deliberately chosen local voice.
            # Startup includes model verification, PyTorch import and loading.
            # Do not keep killing a cold CPU worker at the warm 10-second budget.
            budget = self._synthesis_timeout_s
            if not engine.has_warm_worker and budget > 0:
                budget = max(45.0, budget)
            try:
                wav = _speak_timed(
                    lambda: engine.speak(
                        text, voice_id, cancel_event=self._thread_stop, **speak_kwargs
                    ),
                    budget,
                    engine=engine,
                    cancel=self._thread_stop,
                )
            except (Timeout, _StageStopped):
                engine.cancel()
                raise
            return wav, False
        wav, fell_back = synthesize_with_fallback(
            engine,
            self._fallback_engine if self._engine_name == "edge" else None,
            text,
            voice_id,
            timeout_s=self._synthesis_timeout_s,
            model_prepare_timeout_s=self._model_prepare_timeout_s,
            cancel=self._thread_stop,
            **speak_kwargs,
        )
        return wav, fell_back

    def _synthesize_timed(self, text: str) -> _Speech:
        t0 = time.perf_counter()
        wav, fell_back = self._synthesize(text, self._voice_id)
        return _Speech(wav, fell_back, monotonic_ms(t0))

    def _speak_kwargs(self, voice_id: str) -> dict:
        """Per-voice synthesis kwargs — ``speed`` only when a tuning is saved."""
        tuning = get_voice_tuning(voice_id)
        kwargs: dict = {}
        if abs(tuning.speed - DEFAULT_SPEED) > 1e-9:
            kwargs["speed"] = tuning.speed
        return kwargs

    async def _supervise(self, listener: Any, channel: str, stop: asyncio.Event) -> None:
        attempt = 0
        while not stop.is_set():
            self._emit(f"Подключение к #{channel}…", "reconnecting" if attempt else "connecting")
            try:
                await listener.connect(channel)
            except RuntimeError:
                raise  # credentials / bad channel — fatal
            except Exception as exc:
                attempt += 1
                # M2: a finished stream / broken ID never heals by retrying —
                # stop after 3 attempts with a clear status, not forever.
                if self._platform == "youtube" and attempt >= 3:
                    raise RuntimeError(
                        "YouTube: 3 попытки не помогли — стрим завершён или ID битый"
                    ) from exc
                delay = min(self._reconnect_delay * 2 ** (attempt - 1), 30.0)
                self._log.reconnect_attempt(
                    platform=self._platform,
                    attempt=attempt,
                    reason=type(exc).__name__,
                    backoff_s=delay,
                )
                self._emit(
                    f"Не удалось подключиться: {exc} — повтор через {delay}с", "reconnecting"
                )
                try:
                    await asyncio.wait_for(stop.wait(), timeout=delay)
                except TimeoutError:
                    continue
                break
            self._emit(f"Подключено: #{channel}", "connected")
            attempt = 0
            disconnected = asyncio.ensure_future(listener.wait_disconnected())
            stopped = asyncio.ensure_future(stop.wait())
            try:
                await asyncio.wait({disconnected, stopped}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                disconnected.cancel()
                stopped.cancel()
                await asyncio.gather(disconnected, stopped, return_exceptions=True)
            if stop.is_set():
                break
            # G5: a mid-stream fatal disconnect (e.g. the chat subscription was
            # revoked because the token expired) must stop the stream with a clear
            # status instead of reconnecting into a 401 loop.
            fatal = getattr(listener, "fatal_disconnect_reason", None)
            if fatal:
                raise RuntimeError(fatal)
            self._emit("Соединение потеряно — переподключаюсь…", "reconnecting")
            # A mid-stream drop must be as visible as a failed first connect,
            # otherwise the reconnect branch is untestable from the log alone.
            attempt += 1
            delay = min(self._reconnect_delay * 2 ** (attempt - 1), 30.0)
            self._log.reconnect_attempt(
                platform=self._platform,
                attempt=attempt,
                reason="disconnected",
                backoff_s=delay,
            )
            await asyncio.sleep(delay)


def _default_engine(name: str) -> Any:
    if name == "edge":
        from lindoma.tts.edge_engine import EdgeTTSEngine

        return EdgeTTSEngine()
    if name == "silero":
        from lindoma.tts.silero_engine import SileroEngine

        return SileroEngine()
    if name == "kokoro":
        from lindoma.tts.kokoro_engine import KokoroEngine

        return KokoroEngine()
    from lindoma.tts.piper_engine import PiperEngine

    return PiperEngine()


def build_listener(platform: str) -> Any:
    """Build the chat listener for ``platform`` (``"twitch"`` | ``"youtube"``).

    Unknown platforms fall back to Twitch, matching the historical default.
    """
    if (platform or "").lower() == "youtube":
        from lindoma.chat.listeners import YouTubeListener

        return YouTubeListener()
    from lindoma.chat.listeners import TwitchListener

    return TwitchListener()


def _default_listener(platform: str = "twitch") -> Any:
    return build_listener(platform)
