"""Simple-mode runtime — the chat -> FIFO -> synth -> play pipeline.

Extracted from ``scripts/test_twitch_slice.py`` (step 3) so the GUI simple
mode and the slice scripts share ONE copy of the logic:

    chat message -> clamp -> FIFO queue -> sequential worker
    (voice loaded once via ensure_voice, then synth -> play, strictly one
    message at a time) + auto-reconnect on permanent websocket close.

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
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from types import TracebackType
from typing import TYPE_CHECKING, Literal, Protocol, TypeAlias, TypeVar, TypedDict, Unpack, cast

from lindoma.core import author_speech, focus_mode, mention_speech
from lindoma.chat.listeners import ChatEventListener, ChatMessage, clamp_text
from lindoma.chat.twitch_session import TwitchSessionError, normalize_twitch_channel
from lindoma.chat.youtube_target import youtube_video_id
from lindoma.core.text_limits import DEFAULT_TEXT_LIMIT, MAX_RAW_CHAT, text_limit
from lindoma.core import audio_devices, chorus
from lindoma.core.logger import get_logger, monotonic_ms
from lindoma.hardware.performance import PerformanceUnavailable
from lindoma.core.message_filters import (
    FilterSettings,
    FilteredSynthesis as _FilteredSynthesis,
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

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray
    from lindoma.core.stream_buffer import SpeechBuffer, SynthesisResult
    from lindoma.chat.listeners import TwitchListener, YouTubeListener
    from lindoma.voices.index import VoiceMetadata
    from lindoma.voices.model import Voice
    from lindoma.voices.registry import VoiceRegistry

_OutputDevice: TypeAlias = str | int | None
_QueueItem: TypeAlias = tuple[str, str, str, float]
_MessageQueue: TypeAlias = asyncio.Queue[_QueueItem | None]
_T = TypeVar("_T")


class _StreamTiming(TypedDict, total=False):
    queue_wait_ms: int
    synthesis_ms: int
    rvc_ms: float
    sequence: int
    engine: str
    compute_device: str | None
    audio_open_ms: float
    first_write_ms: int
    latency_ms: int
    gap_ms: int


class _SpeechTuning(TypedDict, total=False):
    speed: float


class _SileroTuning(_SpeechTuning, total=False):
    allow_typographic_retry: bool


class _SpeechEngine(Protocol):
    def speak(self, text: str, voice_id: str, /, speed: float = 1.0) -> bytes: ...


class _PreparedEngine(_SpeechEngine, Protocol):
    def ensure_voice(self, voice_id: str, /) -> object: ...


class _KokoroVoiceEngine(_PreparedEngine, Protocol):
    def list_voices(self) -> list[Voice]: ...

    def is_ready(self) -> bool: ...


class _SileroVoiceEngine(_PreparedEngine, Protocol):
    @property
    def has_warm_worker(self) -> bool: ...

    def speak(self, text: str, voice_id: str, /, speed: float = 1.0, *,
              cancel_event: threading.Event | None = None,
              allow_typographic_retry: bool = False) -> bytes: ...

    def prepare(self, voice_id: str, /, *, cancel_event: threading.Event | None = None) -> object: ...

    def cancel(self) -> None: ...

    def close(self) -> None: ...


class _ChatSession(Protocol):
    async def connect(self, channel: str, /) -> None: ...

    async def disconnect(self) -> None: ...

    def set_event_listener(self, listener: ChatEventListener, /) -> None: ...

    async def wait_disconnected(self) -> None: ...


class _LegacyPlayer(Protocol):
    def __call__(self, wav: bytes, volume: float, /) -> None: ...


class _RoutedPlayer(Protocol):
    def __call__(self, wav: bytes, volume: float, device: _OutputDevice, /) -> None: ...


class _CancellablePlayer(Protocol):
    def __call__(self, wav: bytes, volume: float, /, *, cancel: threading.Event) -> None: ...


class _CancellableRoutedPlayer(Protocol):
    def __call__(self, wav: bytes, volume: float, device: _OutputDevice, /, *, cancel: threading.Event) -> None: ...


_Player: TypeAlias = _LegacyPlayer | _RoutedPlayer | _CancellablePlayer | _CancellableRoutedPlayer


class _LiveAudioProcessor(Protocol):
    def __call__(self, wav: bytes, /, *, scope: str, cancel: threading.Event,
                 on_fallback: Callable[[str], None]) -> bytes: ...


class _OutputStream(Protocol):
    def __enter__(self) -> _OutputStream: ...

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 traceback: TracebackType | None, /) -> bool | None: ...

    def write(self, data: NDArray[np.float32], /) -> bool: ...

    def abort(self) -> None: ...


class _PlaybackBackend(Protocol):
    def OutputStream(self, *, samplerate: int, channels: int, device: _OutputDevice) -> _OutputStream: ...


DEFAULT_VOICE = "ru_RU-irina-medium"
FALLBACK_VOICE = "ru_RU-irina-medium"
MAX_TEXT = DEFAULT_TEXT_LIMIT
QUEUE_SIZE = 100

# G4: a single synthesis/playback failure only skips that message; the stream
# stops after this many failures IN A ROW. Named constant, not a magic number.
MAX_CONSECUTIVE_FAILURES = 3

# EdgeTTSEngine converts vendor/service failures to ConnectionError (OSError).
# Keep startup and local synthesis independent of optional network libraries.
NETWORK_ERRORS: tuple[type[BaseException], ...] = (OSError,)


@dataclass(frozen=True)
class VoiceOption:
    """A curated voice offered by the simple-mode GUI."""

    id: str
    label: str
    engine: str
    is_default: bool = False
    language: str = ""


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


from lindoma.voices.kokoro_ru_catalog import RU_NAMES


def resolve_engine_name(voice_id: str) -> str:
    """Map a voice id to its engine; unknown voices default to Piper."""
    if voice_id.startswith("kokoro_ru_"):
        if voice_id not in RU_NAMES:
            raise ValueError(f"Unknown Kokoro RU voice: {voice_id}")
        return "kokoro"
    if voice_id.startswith("userkokoro-"):
        return "kokoro"  # ensure_voice checks the exact locally installed package ID.
    if voice_id.startswith("silero_custom_"):
        from lindoma.tts.silero_assets import custom_records
        from lindoma.user_paths import current
        if voice_id not in custom_records(current().cache_dir / "silero"):
            raise ValueError(f"Неизвестный голос Silero: {voice_id}")
        return "silero"
    if voice_id.startswith(("silero_ru_", "silero_cis_ru_")):
        from lindoma.tts.silero_engine import SILERO_VOICE_IDS, CIS_VOICE_IDS
        if voice_id not in SILERO_VOICE_IDS + CIS_VOICE_IDS:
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
_INDEX_META: dict[str, VoiceMetadata] | None = None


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


def _index_meta_by_id() -> dict[str, VoiceMetadata]:
    """Cached ``voice_id -> VoiceMetadata`` map from the bundled index."""
    global _INDEX_META
    if _INDEX_META is None:
        mapping: dict[str, VoiceMetadata] = {}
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
    on_first_write: Callable[[], None] | None = None,
    on_open: Callable[[float], None] | None = None,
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
    _write_to_device(cast(_PlaybackBackend, sd), cast('NDArray[np.float32]', data), sample_rate, target, cancel=cancel, live_volume=live_volume,
                     strict_device=strict_device, on_first_write=on_first_write, on_open=on_open)


def _write_to_device(
    sd: _PlaybackBackend, data: NDArray[np.float32], sample_rate: int, target: _OutputDevice,
    *,
    cancel: threading.Event | None = None,
    live_volume: Callable[[], float] | None = None,
    strict_device: bool = False,
    on_first_write: Callable[[], None] | None = None,
    on_open: Callable[[float], None] | None = None,
) -> None:
    """Write ``data`` to an OutputStream on ``target``; fall back to default.

    ``target`` is a device index/name or ``None`` (system default). When a
    concrete device is requested but unavailable, playback retries on the
    system default so a vanished device never silences the stream silently.
    """
    first_written = False

    def write(device: _OutputDevice) -> None:
        nonlocal first_written
        if cancel is not None and cancel.is_set():
            raise _StageStopped("playback stopped")
        opened = time.perf_counter()
        with sd.OutputStream(samplerate=sample_rate, channels=1, device=device) as stream:
            if on_open:
                try:
                    on_open(monotonic_ms(opened))
                except Exception:
                    pass
            # Keep each blocking PortAudio write short so Stop can discard
            # queued audio instead of draining the complete utterance.
            chunk = max(1, int(sample_rate * 0.02))
            for start in range(0, len(data), chunk):
                if cancel is not None and cancel.is_set():
                    stream.abort()
                    raise _StageStopped("playback stopped")
                block = data[start:start + chunk]
                gain = live_volume() if live_volume is not None else 1.0
                stream.write(block if gain == 1.0 else block * gain)
                if not first_written:
                    first_written = True
                    if on_first_write is not None:
                        # First accepted block is not a measurement of acoustic onset.
                        # A diagnostics observer must never interrupt native playback.
                        try:
                            on_first_write()
                        except Exception:
                            pass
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
    fn: Callable[[], _T],
    timeout_s: float,
    *,
    engine: object | None = None,
    slots: threading.BoundedSemaphore | None = None,
    cancel: threading.Event | None = None,
    stage: str = "синтез",
) -> _T:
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
    outcome: list[tuple[Literal[True], _T] | tuple[Literal[False], BaseException]] = []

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
    result = outcome[0]
    if result[0] is False:
        raise result[1]
    return result[1]


def synthesize_with_fallback(
    engine: _SpeechEngine,
    fallback_engine: _SpeechEngine | None,
    text: str,
    voice_id: str,
    fallback_voice: str = FALLBACK_VOICE,
    timeout_s: float = DEFAULT_SYNTHESIS_TIMEOUT_S,
    *,
    model_prepare_timeout_s: float = DEFAULT_MODEL_PREP_TIMEOUT_S,
    cancel: threading.Event | None = None,
    **speak_kwargs: Unpack[_SpeechTuning],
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
                    lambda: cast(_PreparedEngine, fallback_engine).ensure_voice(fallback_voice),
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
    mention_spans: tuple[mention_speech.Span, ...] = ()
    group_count: int = 1


@dataclass(frozen=True)
class PlayedMessage:
    """One completed utterance; retained only in this controller's bounded RAM."""
    user: str
    message: str
    platform: str
    message_id: str
    completed_at: float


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
        engines: Mapping[str, _SpeechEngine] | None = None,
        fallback_engine: _SpeechEngine | None = None,
        listener_factory: Callable[[], _ChatSession] | None = None,
        player: _Player | None = None,
        live_audio_processor: _LiveAudioProcessor | None = None,
        on_status: Callable[[str, str], None] | None = None,
        max_messages: int = 0,
        max_text: int | None = None,
        queue_size: int | None = None,
        max_consecutive_failures: int = MAX_CONSECUTIVE_FAILURES,
        join_timeout: float = 15.0,
        reconnect_delay: float = 2.0,
        list_devices: Callable[[], list[audio_devices.OutputDevice]] | None = None,
        filter_settings: FilterSettings | None = None,
        synthesis_timeout_s: float | None = None,
        clock: Callable[[], float] | None = None,
        platform: str = "twitch",
        model_prepare_timeout_s: float = DEFAULT_MODEL_PREP_TIMEOUT_S,
    ) -> None:
        self._engines: dict[str, _SpeechEngine] = dict(engines) if engines else {}
        from lindoma.core.stream_buffer import AgeClock, StreamOptions
        self.options = StreamOptions.load()
        self._age_clock = AgeClock()
        self._received: dict[str, float] = {}
        self._age_received: dict[str, float] = {}
        self._source_eof = False
        self._speed_revision = self._model_revision = 0
        self._lane = threading.Lock()
        self._warm_cancel = threading.Event()
        self._timing: _StreamTiming = {}
        self._voice_gain = 1.0
        self.ready_count = 0
        self.rendering = self.warming = False
        self.last_synth_ms: int | None = None
        self.last_latency_ms: int | None = None
        self._previous_end: float | None = None
        self._arrival: float
        self._play_start: float
        self._shared = False
        self._fallback_engine: _SpeechEngine | None = fallback_engine
        self._listener_factory = listener_factory
        self.strict_device = False  # GUI opts in for an explicitly selected route.
        self._player = player or play_wav
        self._live_audio_processor = live_audio_processor
        self.on_status = on_status
        self.distinguish_terminal_errors = False  # Keep the existing callback contract for non-GUI clients.
        self._max_messages = max_messages
        self._max_text = None if max_text is None else text_limit(max_text)
        self._queue_size_override = queue_size
        self._queue_size = queue_size if type(queue_size) is int and 1 <= queue_size <= 500 else self.options.size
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
            synthesis_timeout_s
            if synthesis_timeout_s is not None
            else load_synthesis_timeout_s()
        )
        self._model_prepare_timeout_s = model_prepare_timeout_s
        self._clock = clock
        self._platform = (platform or "twitch").lower()
        self._last_compute_device: str | None = None
        self._voice_registry: VoiceRegistry | None = None
        self._session_edge_ids: set[str] = set()
        # Structured event log for this controller; the level is read from the
        # environment and the destination from apply_user_paths().
        self._log = get_logger("runtime")
        self._run_started_at: float | None = None
        self._current_channel: str = ""
        # Per-run message-hygiene filter (recreated in _run to reset cooldown).
        self._filter = MessageFilter(settings=self._filter_settings, clock=self._clock)
        self._mentions = mention_speech.load()
        self._focus_snapshot = focus_mode.load()
        self._focus_lock = threading.Lock()
        self._focus_revision = 0
        self._mention_languages: dict[str, str] = {}
        self._author_mode = author_speech.load()
        self._last_spoken_author: author_speech.AuthorKey | None = None

        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread_stop = threading.Event()
        self._asyncio_stop: asyncio.Event | None = None
        self._queue: _MessageQueue | None = None
        self._engine_name = "piper"
        self._voice_id = DEFAULT_VOICE
        self._change_lock = threading.Lock()
        self._pending_change: tuple[str, bool] | None = None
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
        # Pause holds BETWEEN messages. Skip interrupts ONLY the keyed current
        # playback; its event must never be reused for a different utterance.
        self._paused = threading.Event()
        self._pause_lock = threading.Lock()
        self._clip_cancel: threading.Event | None = None
        self._pending: dict[str, PendingMessage] = {}
        self._pending_lock = threading.Lock()
        self._chorus = chorus.Chorus()
        self._chorus_switching = False
        self._chorus_revision = 0
        self._played_history: deque[PlayedMessage] = deque(maxlen=100)
        self._active_message_id: str | None = None
        self._inflight_message: PendingMessage | None = None


    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    @property
    def played(self) -> int:
        return self._played

    @property
    def played_history(self) -> list[PlayedMessage]:
        """Oldest first; copy so the GUI cannot mutate the underlying history."""
        with self._pending_lock:
            return list(self._played_history)

    def clear_played_history(self) -> None:
        with self._pending_lock:
            self._played_history.clear()

    @property
    def drop_counts(self) -> dict[str, int]:
        """Safe per-reason counts for the current/last stream, reset on Start."""
        with self._pending_lock:
            return dict(self._dropped_by_reason)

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
            removed = self._pending.pop(message_id, None)
            self._received.pop(message_id, None)
            self._age_received.pop(message_id, None)
        if removed is not None:
            self._note_drop("skipped", "", "", message_id=message_id)
            # The live Queue is owned by its loop; no cross-thread mutation.
            loop, queue = self._loop, self._queue
            if loop is not None and queue is not None:
                try:
                    loop.call_soon_threadsafe(self._compact_waiting, queue)
                except RuntimeError:
                    pass
        return removed is not None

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
        live: dict[str, Voice] = {}
        registry = self._voice_registry
        if registry is not None:
            from lindoma.voices.model import VoiceSource
            for voice in registry.get_voices_by_source(VoiceSource.EDGE):
                edge_ids.add(voice.id)
                live[voice.id] = voice
        self._session_edge_ids = edge_ids
        for voice_id in sorted(edge_ids):
            seen.add(voice_id)
            meta: Voice | VoiceMetadata | None = live.get(voice_id) or meta_by_id.get(voice_id)
            language = getattr(meta, "language", "") if meta is not None else ""
            name = _display_name(voice_id, "edge")
            label = (
                f"{name} (Edge, {language}, облако)"
                if language
                else f"{name} (Edge, облако)"
            )
            options.append(VoiceOption(id=voice_id, label=label, engine="edge", language=language))
        from lindoma.core.community_voices import records as imported_records
        imported = imported_records(None, installed_only=True)
        for voice_id in installed_piper_voices():
            if voice_id in seen:
                continue
            seen.add(voice_id)
            meta = meta_by_id.get(voice_id)
            language = getattr(meta, "language", "") if meta is not None else ""
            name = _display_name(voice_id, "piper")
            if voice_id in imported:
                name, language = imported[voice_id]["name"], imported[voice_id]["language"]
            label = (
                f"{name} (Piper, {language}, локально)"
                if language
                else f"{name} (Piper, локально)"
            )
            options.append(VoiceOption(id=voice_id, label=label, engine="piper", language=language))
        try:
            from lindoma.tts.silero_engine import SileroEngine
            silero_ids: Sequence[tuple[str, str]] = [(v.id, v.name) for v in SileroEngine().list_voices() if v.is_local]
        except (ImportError, OSError, ValueError):
            silero_ids = ()
        for voice_id, name in silero_ids:
            options.append(VoiceOption(voice_id, f"{name} (Silero, локально)", "silero", language="ru"))
        try:
            kokoro = cast(_KokoroVoiceEngine, self._engines.get("kokoro") or _default_engine("kokoro"))
            # User-installed packs can be ready without the shared official pack.
            list_voices: Callable[[], list[Voice]] | None = getattr(kokoro, "list_voices", None)
            if callable(list_voices):
                for voice in list_voices():
                    if ((voice.id.startswith("userkokoro-") or voice.id in RU_NAMES) and voice.is_local
                            and voice.id not in seen):
                        seen.add(voice.id)
                        options.append(VoiceOption(
                            voice.id, f"{voice.name} (Kokoro, {voice.language}, локально)", "kokoro", language=voice.language))
            if not kokoro.is_ready():
                self._mention_languages = {option.id: option.language for option in options if option.language}
                return options  # The separate catalog offers official installation.
        except (ImportError, OSError):
            self._mention_languages = {option.id: option.language for option in options if option.language}
            return options
        for voice_id, meta in sorted(meta_by_id.items()):
            if voice_id in seen or voice_id in RU_NAMES or getattr(meta, "engine", "") != "kokoro":
                continue
            seen.add(voice_id)
            language = getattr(meta, "language", "")
            name = _display_name(voice_id, "kokoro")
            label = (
                f"{name} (Kokoro, {language}, локально)"
                if language
                else f"{name} (Kokoro, локально)"
            )
            options.append(VoiceOption(id=voice_id, label=label, engine="kokoro", language=language))
        self._mention_languages = {option.id: option.language for option in options if option.language}
        return options

    def set_voice_registry(self, registry: VoiceRegistry) -> None:
        """Share the desktop library's local Edge snapshot without a network call."""
        self._voice_registry = registry
        if "silero" not in self._engines and hasattr(registry, "_get_engine"):
            self._engines["silero"] = cast(_SpeechEngine, registry._get_engine("silero"))
            self._shared = True

    def warm_voice(self, voice: str, *, restart: bool = False, unload: bool = False) -> bool:
        engine = cast(_SileroVoiceEngine | None, self._engines.get("silero"))
        if not self._shared or not engine or (not unload and not voice.startswith("silero_")):
            return False
        if self.warming or (not restart and not unload and not self.options.prewarm):
            return False
        self.warming = True
        self._warm_cancel.clear()
        age_clock = self._age_clock
        hold = object()
        age_clock.freeze(hold)
        def run() -> None:
            try:
                with self._lane:
                    if self._warm_cancel.is_set():
                        return
                    available = getattr(engine, "stream_available", None)
                    if available is not None:
                        available.clear()
                    if restart or unload:
                        self._model_revision += 1
                        engine.close()
                        self._log.log("stream_recovery", engine="silero", reason="manual")
                    if not unload:
                        engine.prepare(voice, cancel_event=self._warm_cancel)
            except Exception:
                self._emit(self.translate_status("Прогрев Silero не удался", "Silero warm-up failed"), "error")
            finally:
                available = getattr(engine, "stream_available", None)
                if available is not None:
                    available.set()
                age_clock.thaw(hold)
                self.warming = False
        try:
            threading.Thread(target=run, daemon=True, name="stream-warm").start()
        except RuntimeError:
            age_clock.thaw(hold)
            self.warming = False
            raise
        return True

    def shutdown_voice(self) -> None:
        self._warm_cancel.set()
        if self._shared:
            cast(_SileroVoiceEngine, self._engines["silero"]).close()

    def _mention_text(self, text: str, voice: str, mid: str) -> tuple[str, bool]:
        if "@" not in text:
            return text, False
        meta = _index_meta_by_id().get(voice)
        language = getattr(meta, "language", "") or self._mention_languages.get(voice, "")
        with self._pending_lock:
            pending = self._pending.get(mid)
        trusted = pending.mention_spans if isinstance(pending, PendingMessage) and pending.message == text else ()
        return mention_speech.checked_speech(
            text, self._mentions, self._filter, russian=mention_speech.is_russian_voice(voice, language),
            platform=self._platform, trusted=trusted)

    def _author_identity(self, mid: str) -> author_speech.AuthorKey | None:
        if self._author_mode == "never":
            return None
        with self._pending_lock:
            pending = self._pending.get(mid)
        return author_speech.identity(pending.platform, pending.user) if pending is not None else None

    def _author_input(self, mid: str, text: str, voice: str,
                      previous: author_speech.AuthorKey | None) -> str | None:
        key = self._author_identity(mid)
        if key is None or (self._author_mode == "change" and key == previous):
            return None
        with self._pending_lock:
            pending = self._pending.get(mid)
        if pending is None:
            return None
        from lindoma.tts.silero_engine import SileroTextError
        try:
            spoken, _ = self._mention_text(text, voice, mid)
            if self._engine_name == "silero":
                spoken = self._silero_checked_text(spoken, voice)
        except (_FilteredSynthesis, SileroTextError):
            return None
        return author_speech.compose(
            spoken, pending.user, voice, self._filter, platform=self._platform,
            limit=self._max_text or text_limit(self._filter.settings.stream_text_limit),
            silero=self._engine_name == "silero")

    def _render_stream(self, text: str, voice: str) -> SynthesisResult:
        from lindoma.tts.silero_engine import SileroWorkerError
        while not self._lane.acquire(timeout=.05):
            if self._thread_stop.is_set():
                raise _StageStopped("stopped")
        try:
            if self._thread_stop.is_set():
                raise _StageStopped("stopped")
            if self._engine_name != "silero":
                return self._synthesize(text, voice)
            text = self._silero_checked_text(text, voice)
            try:
                return self._synthesize(text, voice)
            except (SileroWorkerError, Timeout) as exc:
                if self._thread_stop.is_set():
                    raise _StageStopped("stopped") from None
                if not self.options.recover or not (isinstance(exc, Timeout)
                        or getattr(exc, "retryable", False) is True):
                    raise
                # One transient restart only before any WAV was returned.
                self._log.log("stream_recovery", engine="silero",
                              reason="timeout" if isinstance(exc, Timeout) else "worker")
                if not isinstance(exc, Timeout):
                    cast(_SileroVoiceEngine, self._engines["silero"]).cancel()
                if self._thread_stop.is_set():
                    raise _StageStopped("stopped")
                return self._synthesize(text, voice)
        finally:
            self._lane.release()

    def _silero_checked_text(self, text: str, voice: str | None = None) -> str:
        checked, _ = self._filter.checked_silero_text(
            text, self._voice_id if voice is None else voice, platform=self._platform)
        return checked

    def _allow_silero_typography(self, text: str, voice: str) -> bool:
        return self._filter.allows_silero_retry(text, voice, platform=self._platform)

    def _silero_failure(self, exc: BaseException, msg_id: str) -> None:
        """Report a fixed stage, never log exception strings or the utterance."""
        from lindoma.tts.silero_engine import SileroTextError
        labels = {
            "no_memory": ("Для Silero не хватает памяти. Закройте лишние программы или выберите другой голос.", "Not enough memory for Silero. Close other programs or choose another voice."),
            "request": ("Некорректные параметры запроса к Silero.", "Invalid Silero request settings."),
            "normalization": ("Нет текста, который Silero может прочитать.", "No readable text for Silero."),
            "accent": ("Silero не удалось расставить ударения.", "Silero stress processing failed."),
            "model_input": ("Silero не смог произнести эту фразу.", "Silero could not speak this phrase."),
            "model_system": ("Ошибка модели Silero. Проверьте голос в тестовом чате.", "Silero model error. Test the voice in Test Chat."),
            "audio": ("Silero вернул некорректный звук. Проверьте голос в тестовом чате.", "Invalid audio from Silero. Test the voice in Test Chat."),
            "protocol": ("Ошибка связи с локальным модулем Silero.", "Local Silero worker communication error."),
            "cancel": ("Синтез Silero отменён.", "Silero synthesis was cancelled."),
            "timeout": ("Silero не ответил вовремя. Проверьте нагрузку.", "Silero timed out. Check system load."),
        }
        code = "timeout" if isinstance(exc, Timeout) else getattr(exc, "stage_code", None)
        code = code if isinstance(code, str) and code in labels else "protocol"
        self._log.log("silero_failure", engine="silero", stage=code, message_id=msg_id)
        from lindoma.tts.silero_engine import SileroExpandedLengthError
        status = (("После преобразования чисел фраза слишком длинная для Silero.",
                   "The phrase is too long for Silero after expanding numbers.")
                  if isinstance(exc, SileroExpandedLengthError) else labels[code])
        self._emit(self.translate_status(*status),
                   "info" if isinstance(exc, SileroTextError) and code in ("normalization", "model_input") else "error")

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

        The message currently being synthesized or played finishes first;
        everything behind it waits until :meth:`resume` is called.
        """
        with self._pause_lock:
            self._age_clock.freeze("pause")
            self._paused.set()
        self._emit(self.translate_status('Пауза: следующее сообщение не будет запущено', 'Paused: the next message will wait'), "paused")

    def resume(self) -> None:
        """Release the worker held by :meth:`pause`."""
        with self._pause_lock:
            self._paused.clear()
            self._age_clock.thaw("pause")
        self._emit(self.translate_status('Возобновлено', 'Resumed'), "playing" if self.active_message_id else "idle")

    def skip_current(self, message_id: str) -> bool:
        """Interrupt just the displayed utterance. A stale/duplicate click is inert."""
        with self._pending_lock:
            if (not message_id or self._active_message_id != message_id
                    or self._clip_cancel is None or self._clip_cancel.is_set()
                    or self._thread_stop.is_set()):
                return False
            self._clip_cancel.set()
            return True

    def skip(self) -> bool:
        """Compatibility entry point; never spend an idle click on a future arrival."""
        mid = self.active_message_id
        return bool(mid and self.skip_current(mid))

    def clear(self) -> None:
        """Drop awaiting work; do not interrupt synthesis or playback already started."""
        loop, queue = self._loop, self._queue
        if loop is not None and loop.is_running() and queue is not None:
            try:
                loop.call_soon_threadsafe(self._clear_queue, queue)
                return
            except RuntimeError:
                pass  # The session ended while scheduling.
        self._discard_waiting("cleared")

    def voice_tuning(self, voice_id: str) -> VoiceTuning:
        """Return the persisted per-voice volume/speed for ``voice_id``."""
        return get_voice_tuning(voice_id)

    def set_voice_tuning(
        self, voice_id: str, volume: float, speed: float
    ) -> VoiceTuning:
        """Persist per-voice volume/speed; applied at the next synth/play."""
        previous = get_voice_tuning(voice_id)
        tuning = save_voice_tuning(voice_id, volume, speed)
        if voice_id == self._voice_id:
            self._voice_gain = tuning.volume
            if previous.speed != tuning.speed:
                self._speed_revision += 1
        return tuning

    def start(
        self, channel: str, voice_id: str = DEFAULT_VOICE, device: str | None = None,
        *, platform: str | None = None,
    ) -> None:
        """Start the pipeline in a background thread. Raises on bad input.

        ``device`` is the output device name (or None for the system default);
        it is resolved against the enumerated outputs and forwarded to every
        :func:`sounddevice.play` call (step A1).
        """
        from lindoma.core.privacy import require_network
        require_network()
        if self.running:
            raise RuntimeError("Simple mode is already running")
        selected_platform = self._platform if platform is None else platform.lower()
        if not (channel or "").strip().lstrip("#").strip():
            raise ValueError("Channel is empty")
        if selected_platform == "twitch":
            channel = normalize_twitch_channel(channel)
        elif selected_platform == "youtube":
            channel = youtube_video_id(channel)
        else:
            raise ValueError("Unsupported chat platform")
        # Read one strict policy snapshot before opening a listener, audio or
        # an engine. The run keeps this snapshot until the next connection.
        self._filter = MessageFilter(settings=self._filter_settings, clock=self._clock)
        self._mentions = mention_speech.load()
        self._author_mode = author_speech.load()
        self._last_spoken_author = None
        self._filter.require_valid_policy()
        self._platform = selected_platform
        self._stop_requested = False
        self._last_compute_device = None
        from lindoma.core.stream_buffer import AgeClock, StreamOptions
        self.options = StreamOptions.load()
        self._age_clock = AgeClock()
        self._age_clock.freeze("startup")
        self._source_eof = False
        override = self._queue_size_override
        self._queue_size = override if type(override) is int and 1 <= override <= 500 else self.options.size
        self._previous_end = self.last_synth_ms = self.last_latency_ms = None
        self.ready_count = 0
        self._thread_stop.clear()
        self._error = None
        # G4: the consecutive-failure counter lives within one active session.
        self._consecutive_failures = 0
        self._played = 0
        self._dropped = 0
        self._paused.clear()
        self._session_id = uuid.uuid4().hex[:8]
        self._msg_seq = 0
        with self._pending_lock:
            self._dropped_by_reason.clear()
        self._last_message_at = None
        self._idle_emitted = False
        with self._pending_lock:
            self._pending.clear()
            self._chorus.clear()
            self._chorus_revision += 1
            self._received.clear()
            self._age_received.clear()
        with self._change_lock:
            self._pending_change = None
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
            if voice_id.startswith("userkokoro-") or voice_id in RU_NAMES:
                # Never attempt the official pack download for an imported ID.
                cast(_PreparedEngine, self._engines["kokoro"]).ensure_voice(voice_id)
            else:
                ready = getattr(self._engines["kokoro"], "is_ready", None)
                if callable(ready) and not ready():
                    raise ValueError("Установите общий пакет Kokoro в каталоге голосов.")
        if self._engine_name == "silero":
            if "silero" not in self._engines:
                self._engines["silero"] = _default_engine("silero")
            cast(_PreparedEngine, self._engines["silero"]).ensure_voice(voice_id)
        if self._fallback_engine is None:
            self._fallback_engine = self._engines["piper"]

        self._emit(self.translate_status('Запуск: #{v0}, голос {v1}', 'Starting: #{v0}, voice {v1}').format(v0=channel, v1=voice_id), "info")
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
        self._signal_session_stop()
        if not self._shared or not self.options.retain:
            self._warm_cancel.set()
        if (not self._shared or not self.options.retain) and self._engine_name == "silero" and "silero" in self._engines:
            cast(_SileroVoiceEngine, self._engines["silero"]).cancel()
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


    @staticmethod
    def translate_status(ru: str, en: str) -> str:
        """Desktop injects its UI translator; headless callers do not require Qt."""
        return ru

    def _safe_fatal_status(self, error: BaseException) -> str:
        # Only recognize application-owned prefixes. A service response may
        # contain credentials or chat; never display its raw message.
        if isinstance(error, PerformanceUnavailable):
            return self.translate_status("Выбранное вычислительное устройство недоступно. Проверьте Настройки → Производительность.",
                                         "The selected compute device is unavailable. Check Settings → Performance.")
        if isinstance(error, TwitchSessionError):
            messages = {
                "invalid_channel": ("Укажите имя канала Twitch или полную ссылку на его страницу.", "Enter a Twitch channel name or its full channel URL."),
                "channel_not_found": ("Канал Twitch не найден. Проверьте имя канала.", "Twitch channel not found. Check the channel name."),
                "not_configured": ("Проверьте вход в Twitch и разрешение на чтение чата.", "Check Twitch sign-in and permission to read chat."),
                "auth": ("Проверьте вход в Twitch и разрешение на чтение чата.", "Check Twitch sign-in and permission to read chat."),
                "forbidden": ("Twitch отказал в доступе к этому чату (403). Проверьте ограничения канала и права аккаунта.", "Twitch denied access to this chat (403). Check channel restrictions and your account permissions."),
                "revoked": ("Подписка на чат отозвана. Проверьте авторизацию Twitch.", "Chat subscription revoked. Check your Twitch sign-in."),
                "conflict": ("Подписка занята. Закройте другое подключение Lindoma к этому чату и повторите.", "The chat subscription is already in use. Close the other Lindoma session and retry."),
                "api": ("Twitch отклонил запрос подключения. Проверьте имя канала и диагностику.", "Twitch rejected the connection request. Check the channel name and diagnostics."),
                "network": ("Не удалось связаться с Twitch. Проверьте соединение и повторите.", "Could not reach Twitch. Check the connection and retry."),
            }
            return self.translate_status(*messages.get(error.code, ("Не удалось подключить чат Twitch. Проверьте диагностику.", "Could not connect Twitch chat. Check diagnostics.")))
        from lindoma.tts.silero_engine import SileroNotReadyError, SileroWorkerError
        from lindoma.tts.errors import KokoroModelNotReady
        if isinstance(error, (SileroNotReadyError, KokoroModelNotReady)):
            return self.translate_status("Проверьте установку выбранной модели в каталоге голосов.",
                                         "Check the selected model installation in the voice catalog.")
        if isinstance(error, (SileroWorkerError, Timeout)):
            return self.translate_status("Подготовка или синтез голосом не завершились. Проверьте диагностику.",
                                         "Voice preparation or synthesis did not finish. Check diagnostics.")
        value = str(error)
        if value.startswith("Подписка на чат отозвана"):
            return self.translate_status("Подписка на чат отозвана. Проверьте авторизацию Twitch.",
                                         "Chat subscription revoked. Check your Twitch sign-in.")
        if value.startswith(("Токен Twitch", "Требуется повторная авторизация Twitch",
                             "Twitch credentials missing", "LINDOMA_TWITCH_TOKEN")):
            return self.translate_status("Проверьте вход в Twitch и разрешение на чтение чата.",
                                         "Check Twitch sign-in and permission to read chat.")
        if value.startswith("Twitch channel not found"):
            return self.translate_status("Канал Twitch не найден.", "Twitch channel not found.")
        if value.startswith("Twitch отказал в доступе (403)"):
            return self.translate_status("Twitch отказал в доступе к этому чату (403). Проверьте ограничения канала и права аккаунта.",
                                         "Twitch denied access to this chat (403). Check channel restrictions and your account permissions.")
        if value.startswith("Подписка на чат Twitch уже занята"):
            return self.translate_status("Подписка занята. Закройте другое подключение Lindoma к этому чату и повторите.",
                                         "The chat subscription is already in use. Close the other Lindoma session and retry.")
        if value in {"Twitch API error 400", "Twitch API error 404", "Twitch API error 422"}:
            return self.translate_status(f"Twitch отклонил запрос подключения ({value[-3:]}). Проверьте имя канала и диагностику.",
                                         f"Twitch rejected the connection request ({value[-3:]}). Check the channel name and diagnostics.")
        if value.startswith(("YouTube-чат недоступен", "YouTube: 3 попытки")):
            return self.translate_status("Проверьте ссылку и убедитесь, что эфир ещё идёт.",
                                         "Check the YouTube link and confirm the stream is live.")
        return type(error).__name__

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
            self._emit(self.translate_status('Устройство «{v0}» пропало — воспроизвожу на default', 'Device “{v0}” disappeared; using system output').format(v0=name), "error")
            return None
        index = audio_devices.resolve_device_index(name, devices)
        return index if index is not None else resolved

    def _resolve_engine(self, voice_id: str) -> str:
        """Resolve a voice id to its engine without touching the network.

        Prefer curated options, installed Piper models and the local index.
        Older installs without an index can still resolve known Kokoro voices.
        """
        if voice_id.startswith(("silero_ru_", "silero_cis_ru_", "silero_custom_", "userkokoro-", "kokoro_ru_")):
            return resolve_engine_name(voice_id)
        for option in CURATED_VOICES:
            if option.id == voice_id:
                return option.engine
        if is_voice_installed(voice_id):
            return "piper"
        if voice_id in self._session_edge_ids or voice_id in _edge_voice_ids():
            return "edge"
        meta = _index_meta_by_id().get(voice_id)
        if getattr(meta, "engine", "") == "kokoro":
            return "kokoro"
        from lindoma.tts.kokoro_engine import KOKORO_VOICE_IDS

        if voice_id in KOKORO_VOICE_IDS:
            return "kokoro"
        return resolve_engine_name(voice_id)

    async def _process_live_audio(self, wav: bytes) -> tuple[bytes, bool, bool]:
        # Keep ownership until the bounded operation has actually stopped.
        # Cancelling to_thread by itself only cancels the asyncio waiter.
        bypassed = False

        def fallback(_code: str) -> None:
            nonlocal bypassed
            bypassed = True

        processor = self._live_audio_processor
        assert processor is not None  # Only installed processors reach this stage.
        job = asyncio.create_task(asyncio.to_thread(
            processor, wav, scope="live", cancel=self._thread_stop, on_fallback=fallback,
        ))
        try:
            result = await asyncio.shield(job)
            # Disabled returns the original object, without invoking fallback.
            return result, result is not wav or bypassed, bypassed
        except asyncio.CancelledError:
            self._signal_session_stop()
            await asyncio.gather(job, return_exceptions=True)
            raise

    def _signal_session_stop(self) -> None:
        self._thread_stop.set()
        with self._pending_lock:
            if self._clip_cancel is not None:
                self._clip_cancel.set()

    def _play_identified(self, wav: bytes, cancel: threading.Event) -> None:
        # Keep ownership even when an injected legacy player does not support
        # cancellation. A new player never overlaps one which has not returned.
        try:
            if cancel.is_set() or self._thread_stop.is_set():
                raise _StageStopped("playback stopped")
            self._play_current(wav)
        except Exception as exc:
            if cancel.is_set() or self._thread_stop.is_set():
                raise _StageStopped("playback stopped") from exc
            raise
        finally:
            # Atomically retire the displayed ID when this player returns, not
            # later after waiting for speculative synthesis on the event loop.
            with self._pending_lock:
                if self._clip_cancel is cancel:
                    self._active_message_id = None
                    self._clip_cancel = None
        if cancel.is_set():
            raise _StageStopped("playback stopped")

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
        positional = [p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        wants_device = ((len(positional) >= 3 and positional[2].name != "cancel")
                        or any(p.kind == p.VAR_POSITIONAL for p in params))
        accepts_cancel = any(p.name == "cancel" and p.kind != p.POSITIONAL_ONLY
                             or p.kind == p.VAR_KEYWORD for p in params)
        with self._pending_lock:
            cancel = self._clip_cancel or self._thread_stop
        # Per-voice volume multiplies the master volume (slice 1).
        voice_gain = get_voice_tuning(self._voice_id).volume
        self._voice_gain = voice_gain
        volume = self._volume * voice_gain
        if self._thread_stop.is_set():
            raise _StageStopped("playback stopped")
        if player is play_wav:
            play_wav(wav, 1.0, self._device, cancel=cancel,
                   live_volume=lambda: self._volume*self._voice_gain, strict_device=self.strict_device,
                   on_open=lambda ms: self._timing.update(audio_open_ms=ms),
                   on_first_write=self._first_block)
        # Signature inspection above establishes which optional arguments the
        # injected player actually accepts; preserve the original call shapes.
        elif wants_device and accepts_cancel:
            cast(_CancellableRoutedPlayer, player)(wav, volume, self._device, cancel=cancel)
        elif wants_device:
            cast(_RoutedPlayer, player)(wav, volume, self._device)
        elif accepts_cancel:
            cast(_CancellablePlayer, player)(wav, volume, cancel=cancel)
        else:
            cast(_LegacyPlayer, player)(wav, volume)

    def _first_block(self) -> None:
        now = time.perf_counter()
        self.last_latency_ms = round(1000*(now-self._arrival))
        self._timing.update(first_write_ms=round(1000*(now-self._play_start)), latency_ms=self.last_latency_ms)
        if self._previous_end is not None and self._arrival <= self._previous_end:
            self._timing["gap_ms"] = round(1000*(now-self._previous_end))

    def _has_pending(self, message_id: str) -> bool:
        with self._pending_lock:
            return message_id in self._pending

    def _drop_pending(self, message_id: str) -> bool:
        with self._pending_lock:
            present = self._pending.pop(message_id, None) is not None
            self._received.pop(message_id, None)
            self._age_received.pop(message_id, None)
            if self._inflight_message and self._inflight_message.message_id == message_id:
                self._inflight_message = None
                present = True
            return present

    def _discard(self, message_id: str, reason: str) -> None:
        if self._drop_pending(message_id):
            self._note_drop(reason, "", "", message_id=message_id)

    def _discard_waiting(self, reason: str, *, include_current: bool = False) -> None:
        with self._pending_lock:
            ids = set(self._pending)
            if self._inflight_message:
                mid = self._inflight_message.message_id
                if include_current:
                    ids.add(mid)
                    self._inflight_message = None
                else:
                    ids.discard(mid)
            self._pending.clear()
            self._chorus.clear()
            self._chorus_revision += 1
            for mid in ids:
                self._received.pop(mid, None)
                self._age_received.pop(mid, None)
        for mid in sorted(ids):
            self._note_drop(reason, "", "", message_id=mid)

    def _expired(self, message_id: str) -> bool:
        with self._pending_lock:
            received = self._age_received.get(message_id)
        max_age = self._filter.settings.max_message_age_s
        return received is not None and max_age > 0 and self._age_clock.now() - received > max_age

    def _compact_waiting_locked(self, queue: _MessageQueue) -> None:
        """Remove tombstones without changing FIFO; caller holds _pending_lock."""
        kept: list[_QueueItem | None] = []
        while True:
            try:
                item = queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            queue.task_done()
            if item is None or item[2] in self._pending:
                kept.append(item)
        for item in kept:
            queue.put_nowait(item)

    def _compact_waiting(self, queue: _MessageQueue) -> None:
        if self._queue is queue:
            with self._pending_lock:
                self._compact_waiting_locked(queue)

    def _clear_queue(self, queue: _MessageQueue) -> None:
        """Publish the clear atomically on the owner loop, including prefetched work."""
        if self._queue is not queue:
            return
        self._discard_waiting("cleared")
        while True:
            try:
                item = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            queue.task_done()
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
                self.translate_status('Сбоев подряд: {v0} из {v1} ({v2}) — останавливаю озвучку', 'Consecutive failures: {v0} of {v1} ({v2}); stopping playback').format(v0=self._consecutive_failures, v1=limit, v2=what),
                "error",
            )
            self._request_stop()
            return True
        return False

    def _thread_main(self, channel: str, voice_id: str) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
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
                self._discard_waiting("stopped", include_current=True)
                with self._pending_lock:
                    self._active_message_id = None
                    self._clip_cancel = None
                self._queue = self._asyncio_stop = None
                if self._source_eof and not self._stop_requested and self._error is None:
                    status = self.translate_status("Трансляция завершена", "Stream ended")
                else:
                    status = self.translate_status("Остановлено", "Stopped")
                self._emit(status, "stopped")
                if self._error is not None:
                    detail = self._safe_fatal_status(self._error)
                    if self.distinguish_terminal_errors and detail == type(self._error).__name__:
                        detail = self.translate_status("Сессия прервана. Откройте настройки диагностики.", "Session interrupted. Open diagnostics in Settings.")
                    self._emit(self.translate_status('Ошибка: {v0}', 'Playback stopped with an error: {v0}').format(v0=detail),
                               "terminal_error" if self.distinguish_terminal_errors else "error")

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
        queue: _MessageQueue = asyncio.Queue(maxsize=self._queue_size)
        self._queue = queue
        self._filter.require_valid_policy()

        listener = (
            self._listener_factory()
            if self._listener_factory
            else _default_listener(self._platform)
        )
        listener.set_event_listener(
            ChatEventListener(on_message=self._make_handler(queue))
        )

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
                    self._log.log("session_failure", platform=self._platform, engine=self._engine_name,
                                  stage="chat_connect" if task is supervise_task else "voice_worker",
                                  error_type=type(exc).__name__)
                    raise exc
            if supervise_task in done and self._source_eof and not worker_task.done():
                # A normal end closes reception, not playback. User Stop and
                # worker failures still interrupt the drain.
                await worker_task
        except Exception as exc:
            self._error = exc
            raise
        finally:
            # Release any default-executor thread waiting on bounded daemon
            # work, even if a listener failure (rather than Stop) ended the run.
            self._signal_session_stop()
            if not self.options.retain:
                self._warm_cancel.set()
            if (not self._shared or not self.options.retain) and "silero" in self._engines and hasattr(self._engines["silero"], "close"):
                cast(_SileroVoiceEngine, self._engines["silero"]).close()
            self._request_stop()
            for task in (worker_task, supervise_task, health_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(
                worker_task, supervise_task, health_task, return_exceptions=True
            )
            try:
                await listener.disconnect()
            except Exception:
                pass
            self._discard_waiting("session_error" if self._error is not None else "stopped", include_current=True)
            self._log.session_stopped(
                channel=channel,
                voice=voice_id,
                platform=self._platform,
                reason=self._stop_reason(),
                played=self._played,
            )

    async def _health_loop(self, queue: _MessageQueue, stop: asyncio.Event) -> None:
        """Emit ``system_health`` every 60 s for long E2E runs.

        psutil is a hard dependency, but the import stays inside the loop so a
        broken build (or a test that stubs it out) can never stop the stream.
        """
        interval = 60.0
        # Prime and reuse one psutil object; the first nonblocking CPU sample
        # has no prior interval and must not be reported.
        proc = None
        try:
            import psutil
            proc = psutil.Process()
            proc.cpu_percent(interval=None)
        except Exception:
            proc = None
        while True:
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
                return
            except asyncio.TimeoutError:
                pass
            try:
                memory_mb = proc.memory_info().rss / (1024 * 1024) if proc else 0.0
                cpu_percent = proc.cpu_percent(interval=None) if proc else 0.0
            except Exception:  # noqa: BLE001 - health is best-effort
                memory_mb, cpu_percent = 0.0, 0.0
            self._log.system_health(
                memory_mb=memory_mb,
                cpu_percent=cpu_percent,
                queue_size=queue.qsize(),
                messages_processed=self._played + self._failure_count(),
                uptime_s=monotonic_ms(self._run_started_at or time.perf_counter())
                / 1000.0,
                dropped_by_reason=self.drop_counts,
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
        self, reason: str, user: str, text: str, queue_size: int | None = None,
        message_id: str | None = None,
    ) -> None:
        """D1: count and log one dropped message. Never raises."""
        with self._pending_lock:
            self._dropped_by_reason[reason] = self._dropped_by_reason.get(reason, 0) + 1
        try:
            self._log.message_dropped(
                reason=reason, user=user, text=text, queue_size=queue_size,
                message_id=message_id,
            )
        except Exception:  # noqa: BLE001
            pass

    def set_focus(self, settings: focus_mode.FocusSettings) -> None:
        snapshot = focus_mode.normalized(settings)
        with self._focus_lock:
            self._focus_snapshot = snapshot
            self._focus_revision += 1
        self.invalidate_chorus()

    def invalidate_chorus(self) -> None:
        with self._pending_lock:
            self._chorus.clear()
            self._chorus_revision += 1

    def _group_waiting(self, key: chorus.GroupKey, viewer: bytes, arrived: float, seconds: int) -> bool:
        with self._pending_lock:
            if (self._thread_stop.is_set() or self._chorus_switching or self._pending_change is not None
                    or self._author_mode != "never" or key.generation != self._chorus_revision or key.focus_revision != self._focus_revision
                    or not self.options.group_duplicates
                    or seconds != self.options.group_window_s or key.voice != self._voice_id
                    or key.model_revision != self._model_revision or key.speed_revision != self._speed_revision):
                return False
            candidate = self._chorus.lookup(key, arrived, seconds)
            if candidate is None or not candidate.accepts(viewer, arrived, seconds):
                return False
            mid = candidate.message_id
            pending = self._pending.get(mid)
            if pending is None or (self._inflight_message and self._inflight_message.message_id == mid):
                return False
            age = self._age_received.get(mid)
            limit = self._filter.settings.max_message_age_s
            if age is None or (limit > 0 and self._age_clock.now() - age > limit):
                return False
            candidate.viewers.add(viewer)
            self._pending[mid] = replace(pending, group_count=pending.group_count + 1)
            return True

    def _make_handler(self, queue: _MessageQueue) -> Callable[[ChatMessage], None]:
        session_queue = self._queue is queue

        limit = self._max_text or text_limit(self._filter.settings.stream_text_limit)

        def process_received(user: str, text: str, received_at: float, age_received: float, raw_length: int,
                             trusted: tuple[mention_speech.Span, ...], focus: focus_mode.FocusSettings,
                             focus_revision: int, group_role: chorus.RoleKey | None,
                             group_generation: int) -> None:
            if session_queue and (self._queue is not queue or self._thread_stop.is_set()
                                  or self._source_eof or (self._asyncio_stop is not None and self._asyncio_stop.is_set())):
                return
            # Observe delivery BEFORE filtering. Never send the raw message,
            # viewer or channel to diagnostics, even if DEBUG text is enabled.
            self._msg_seq += 1
            msg_id = f"{self._session_id}:{self._msg_seq}"
            self._log.chat_message_received(
                platform=self._platform, channel="", user="", text="",
                text_length=raw_length, queue_size=queue.qsize(), message_id=msg_id,
            )
            self._last_message_at = received_at
            self._idle_emitted = False
            if raw_length > MAX_RAW_CHAT:
                self._note_drop("input_too_long", "", "", queue.qsize(), message_id=msg_id)
                return
            if not text:
                self._note_drop("empty", "", "", queue.qsize(), message_id=msg_id)
                return
            original = text if group_role is not None and "@" not in text else None
            decision = self._filter.check(user, text, platform=self._platform)
            if decision.action == "skip":
                self._note_drop(decision.reason_code, "", "", queue.qsize(), message_id=msg_id)
                self._emit(self.translate_status('отфильтровано ({v0})', 'Filtered ({v0})').format(v0=self.translate_status(decision.reason, {
                    "нет букв/цифр": "no letters or digits", "ссылка": "link",
                    "кулдаун": "cooldown", "мат": "profanity",
                    "словарь платформы": "platform word list",
                }.get(decision.reason, decision.reason))), "info")
                return
            if not focus_mode.matches(text, focus, platform=self._platform, trusted=trusted):
                # Intentional admission filtering adds only a bounded aggregate, not a
                # new per-message diagnostic event or a viewer cooldown entry.
                with self._pending_lock:
                    self._dropped_by_reason["focus_filtered"] = self._dropped_by_reason.get("focus_filtered", 0) + 1
                return
            trusted = trusted if decision.text == text and len(text) <= limit else ()
            text = decision.text
            if text != original or len(text) > limit:
                original = None
            if len(text) > limit:
                # A cut can create a whole-word match that was not present in the
                # complete message. Recheck the exact prefix, never speak unchecked
                # replacements or mutate the live viewer cooldown twice.
                text = mention_speech.safe_prefix(text, limit)
                checked = self._filter.check(user, text, platform=self._platform)
                if checked.action == "skip" or checked.text != text:
                    reason = checked.reason_code if checked.action == "skip" else "replacement_invalid"
                    self._note_drop(reason, "", "", queue.qsize(), message_id=msg_id)
                    return
            if self._engine_name == "silero" and "@" not in text:
                from lindoma.tts.silero_engine import SileroTextError
                try:
                    if original is None:
                        text = self._silero_checked_text(text)
                    else:
                        text, replaced = self._filter.checked_silero_text(text, self._voice_id, platform=self._platform)
                        if replaced:
                            original = None
                except _FilteredSynthesis as exc:
                    self._note_drop(exc.args[0], "", "", queue.qsize(), message_id=msg_id)
                    self._emit(self.translate_status("Фраза скрыта фильтром озвучки.", "Phrase blocked by the speech filter."), "info")
                    return
                except SileroTextError as exc:
                    self._silero_failure(exc, msg_id)
                    self._note_drop("unsupported_text", "", "", queue.qsize(), message_id=msg_id)
                    return
            self._filter.mark_seen(user)
            options = self.options
            group_key: chorus.GroupKey | None = None
            viewer = chorus.viewer_key(user) if original is not None else None
            seconds = options.group_window_s
            if (options.group_duplicates and self._author_mode == "never" and 2 <= seconds <= 5 and original is not None
                    and viewer is not None and group_role is not None
                    and self._pending_change is None and not self._chorus_switching):
                group_key = chorus.GroupKey(original, text, group_role, self._voice_id, self._model_revision,
                                            self._speed_revision, seconds, group_generation, focus_revision)
                if self._group_waiting(group_key, viewer, received_at, seconds):
                    self._note_drop("duplicate_grouped", "", "", queue.qsize(), message_id=msg_id)
                    return
            dropped_id = None
            with self._pending_lock:
                # The consumer may already hold a not-yet-claimed item during
                # Pause or the speech gap. Count this as waiting, not inflight.
                current_id = self._inflight_message.message_id if self._inflight_message else None
                if session_queue and queue.maxsize > 0:
                    waiting = [mid for mid in self._pending if mid != current_id]
                    if len(waiting) >= queue.maxsize:
                        dropped_id = waiting[0]
                        self._pending.pop(dropped_id, None)
                        self._received.pop(dropped_id, None)
                        self._age_received.pop(dropped_id, None)
                if queue.full():
                    # skip_waiting may have removed an arbitrary middle item.
                    # Sweep tombstones before evicting any legitimate message.
                    self._compact_waiting_locked(queue)
                if queue.full():
                    # Standalone handler use has a physical-only capacity.
                    dropped = queue.get_nowait()
                    queue.task_done()
                    if dropped is not None:
                        dropped_id = dropped[2]
                        self._pending.pop(dropped_id, None)
                        self._received.pop(dropped_id, None)
                        self._age_received.pop(dropped_id, None)
                queue.put_nowait((user, text, msg_id, received_at))
                self._received[msg_id] = received_at
                self._age_received[msg_id] = age_received
                self._pending[msg_id] = PendingMessage(
                    user=user, message=text, platform=self._platform, message_id=msg_id, mention_spans=trusted
                )
                if (group_key is not None and viewer is not None and self._author_mode == "never"
                        and group_key.generation == self._chorus_revision
                        and group_key.focus_revision == self._focus_revision):
                    self._chorus.add(group_key, msg_id, viewer, received_at)
            if dropped_id is not None:
                self._note_drop("queue_full", "", "", queue.qsize(), message_id=dropped_id)

        def handler(msg: ChatMessage) -> None:
            if session_queue and (self._queue is not queue or self._thread_stop.is_set()):
                return
            with self._focus_lock:
                focus = self._focus_snapshot
                focus_revision = self._focus_revision
            received_at = time.perf_counter()
            age_received = self._age_clock.now()
            raw = msg.message
            raw_length = len(raw)
            text = clamp_text(raw, MAX_RAW_CHAT) if raw_length <= MAX_RAW_CHAT else ""
            trusted = getattr(msg, "mention_spans", ()) if text == raw else ()
            group_role = chorus.role_key(msg) if (self.options.group_duplicates and self._author_mode == "never"
                                                  and text == raw) else None
            group_generation = self._chorus_revision if group_role is not None else -1
            # Sequence, per-viewer cooldown, eviction and FIFO must all observe
            # the same order, including callbacks arriving from other threads.
            loop = self._loop
            if loop is not None and loop.is_running():
                try:
                    loop.call_soon_threadsafe(process_received, msg.user, text, received_at, age_received, raw_length,
                                              trusted, focus, focus_revision, group_role, group_generation)
                    return
                except RuntimeError:
                    pass
            if not session_queue:  # standalone handler (no owning event loop)
                process_received(msg.user, text, received_at, age_received, raw_length,
                                 trusted, focus, focus_revision, group_role, group_generation)

        return handler

    def request_voice(self, voice_id: str, *, allow_cloud: bool = False) -> bool:
        """Coalesce requests. Only the serial speech worker changes the active engine."""
        with self._change_lock:
            if not self.running or self._thread_stop.is_set():
                return False
            self._pending_change = (voice_id, allow_cloud)
        self.invalidate_chorus()
        return True

    def _apply_voice_change(self) -> None:
        with self._change_lock:
            change, self._pending_change = self._pending_change, None
            self._chorus_switching = change is not None
        if not change:
            return
        target, allow_cloud = change
        try:
            name = self._resolve_engine(target)
            if name == "edge":
                from lindoma.core.privacy import require_network
                if not allow_cloud:
                    raise ValueError("Cloud selection requires confirmation")
                require_network()
            if name not in self._engines:
                self._engines[name] = _default_engine(name)
            candidate = self._engines[name]
            if name == "piper" and not is_voice_installed(target):
                raise ValueError("Piper voice unavailable")
            if name == "kokoro" and not (target.startswith("userkokoro-") or target in RU_NAMES):
                if not cast(_KokoroVoiceEngine, candidate).is_ready():
                    raise ValueError("Kokoro unavailable")
            if hasattr(candidate, "ensure_voice"):
                _speak_timed(lambda: cast(_PreparedEngine, candidate).ensure_voice(target), self._model_prepare_timeout_s,
                             engine=candidate, slots=_PREPARATION_SLOTS, cancel=self._thread_stop,
                             stage="подготовка голоса")
            if self._thread_stop.is_set():
                return
            self._engine_name, self._voice_id = name, target
            self._emit(target, "voice_applied")
        except _StageStopped:
            return
        except Exception:
            self._emit(target, "voice_rejected")
        finally:
            self.invalidate_chorus()
            self._chorus_switching = False

    async def _worker(
        self, queue: _MessageQueue, voice_id: str, stop: asyncio.Event
    ) -> int:
        from lindoma.core.stream_buffer import SpeechBuffer
        buffer = SpeechBuffer(self)
        try:
            return await self._consume(queue, voice_id, stop, buffer)
        finally:
            if buffer.active is not None:
                await asyncio.gather(buffer.active, return_exceptions=True)
            self.ready_count = 0

    async def _consume(self, queue: _MessageQueue, voice_id: str, stop: asyncio.Event, buffer: SpeechBuffer) -> int:
        engine = self._engines[self._engine_name]
        sequence = 0
        played = 0
        self._last_spoken_author = None
        self._age_clock.freeze("startup")
        if self._engine_name == "silero" and self._shared:
            self.warm_voice(voice_id)
        if hasattr(engine, "ensure_voice"):
            self._emit(self.translate_status('Загрузка голоса {v0}…', 'Loading voice {v0}…').format(v0=voice_id), "info")
            t0 = time.perf_counter()
            try:
                await asyncio.to_thread(
                    _speak_timed,
                    lambda: cast(_PreparedEngine, engine).ensure_voice(voice_id),
                    self._model_prepare_timeout_s,
                    engine=engine,
                    slots=_PREPARATION_SLOTS,
                    cancel=self._thread_stop,
                    stage="подготовка голоса",
                )
            except _StageStopped:
                return played
            except Exception as exc:
                self._log.log("session_failure", platform=self._platform, engine=self._engine_name,
                              stage="voice_prepare", error_type=type(exc).__name__)
                raise
            self._emit(self.translate_status('Голос готов: {v0} ({v1:.1f}s)', 'Voice ready: {v0} ({v1:.1f}s)').format(v0=voice_id, v1=time.perf_counter() - t0), "info")
        else:
            self._emit(self.translate_status('Голос {v0} (Edge TTS, облачный)', 'Voice {v0} (Edge TTS, cloud)').format(v0=voice_id), "info")

        # Shared prewarm is a separate thread. Do not spend the queued users'
        # freshness budget while it holds the model lane.
        deadline = (time.perf_counter() + self._model_prepare_timeout_s
                    if self._model_prepare_timeout_s > 0 else None)
        while self.warming and not stop.is_set() and not self._thread_stop.is_set():
            if deadline is not None and time.perf_counter() >= deadline:
                self._warm_cancel.set()
                raise Timeout("Voice warm-up timed out")
            await asyncio.sleep(.025)
        self._age_clock.thaw("startup")

        while not stop.is_set():
            if self._max_messages and played >= self._max_messages:
                break
            if self._source_eof and queue.empty():
                break
            item = await queue.get()
            queue.task_done()
            if item is None:
                break
            user, text, msg_id, received_at = item
            if self._previous_end is not None and self.options.gap_ms:
                until = self._previous_end + self.options.gap_ms / 1000
                while time.perf_counter() < until and not stop.is_set() and not self._thread_stop.is_set():
                    await asyncio.sleep(min(.02, max(0, until-time.perf_counter())))
            await buffer.collect_done()
            buffer.prune()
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
                self._discard(msg_id, "stopped")
                break
            if not self._has_pending(msg_id):
                continue
            if self._expired(msg_id):
                self._discard(msg_id, "stale")
                self._emit(self.translate_status("Фраза устарела.", "Message expired."), "info")
                continue
            if not self._claim_pending(msg_id):
                continue
            if self._pending_change is not None:
                # A speculative job uses the current engine; finish it on the
                # old revision before mutating engine/voice or cloud selection.
                with self._age_clock.hold():
                    await buffer.collect()
                    job = asyncio.create_task(asyncio.to_thread(self._apply_voice_change))
                    try:
                        await asyncio.shield(job)
                    except asyncio.CancelledError:
                        # Keep mutable engine selection owned until the pending
                        # change returns; a later generation must not inherit it.
                        self._signal_session_stop()
                        await asyncio.gather(job, return_exceptions=True)
                        raise
                if self._thread_stop.is_set():
                    self._discard(msg_id, "stopped")
                    break
                voice_id = self._voice_id
                engine = self._engines[self._engine_name]
            try:
                # A queued message may have been accepted on a different voice.
                # If switching to Silero, show/store only the version authorized
                # for this delivery, not a pre-normalization or blocked spelling.
                render_input = text
                spoken, redacted = self._mention_text(text, voice_id, msg_id)
                if self._engine_name == "silero":
                    if "@" in text:
                        spoken, replaced = self._filter.checked_silero_text(spoken, voice_id, platform=self._platform)
                        redacted = redacted or replaced
                    else:
                        spoken = self._silero_checked_text(spoken)
                if "@" not in text or redacted:
                    text = spoken
                author_input = self._author_input(msg_id, render_input, voice_id, self._last_spoken_author)
                author_key = self._author_identity(msg_id)
                expected_author = author_key if author_input is not None or author_key == self._last_spoken_author else None
                self._emit(f"{user}: {text}", "info")
                # Lazy Silero startup (also after a worker crash/unload) is
                # model preparation rather than viewer backlog. Warm calls
                # retain the usual end-to-end freshness policy.
                if self._engine_name == "silero" and not getattr(engine, "has_warm_worker", True):
                    with self._age_clock.hold():
                        result, synth_ms, wait_ms = await buffer.take(msg_id, render_input, voice_id, received_at, author_input)
                else:
                    result, synth_ms, wait_ms = await buffer.take(msg_id, render_input, voice_id, received_at, author_input)
                if isinstance(result, Exception):
                    raise result
                wav, fell_back = result
            except _StageStopped:
                self._discard(msg_id, "stopped")
                break
            except _FilteredSynthesis as exc:
                self._discard(msg_id, exc.args[0])
                self._emit(self.translate_status("Фраза скрыта фильтром озвучки.", "Phrase blocked by the speech filter."), "info")
                continue
            except PerformanceUnavailable:
                self._discard(msg_id, "synthesis_failed")
                raise  # Explicit unavailable device is not a transient per-message error.
            except Exception as exc:
                # G4: a synthesis error skips THIS message and the worker keeps
                # going; only N consecutive failures stop the stream.
                self._log.synthesis_failed(
                    error_type=type(exc).__name__,
                    fallback_to=getattr(self._fallback_engine, "name", None) if self._engine_name == "edge" else None,
                    engine=self._engine_name,
                    message_id=msg_id,
                )
                from lindoma.tts.silero_engine import SileroTextError, SileroWorkerError
                if self._engine_name == "silero" and isinstance(exc, (SileroWorkerError, Timeout)):
                    self._silero_failure(exc, msg_id)
                    if isinstance(exc, SileroTextError) and exc.stage_code in ("normalization", "model_input"):
                        self._discard(msg_id, "unsupported_text")
                        self._dropped += 1
                        continue
                else:
                    self._emit(self.translate_status('Синтез не удался: {v0}', 'Speech synthesis failed: {v0}').format(v0=type(exc).__name__), "error")
                self._discard(msg_id, "synthesis_failed")
                if (self._shared and self._engine_name == "silero" and self._max_consecutive_failures
                        and self._consecutive_failures + 1 >= self._max_consecutive_failures):
                    self._dropped += 1
                    self._consecutive_failures = 0
                    self.pause()
                    self._emit(self.translate_status(
                        "Silero не отвечает. Чат подключён. Перезапустите Silero или выберите другой голос и нажмите «Продолжить».",
                        "Silero unavailable. Chat remains connected. Restart Silero or change voice, then resume."), "error")
                    continue
                if self._record_failure(exc, self.translate_status("синтез", "synthesis")):
                    break
                continue
            self.last_synth_ms = synth_ms
            actual_engine = "piper" if fell_back else self._engine_name
            self._log.synthesis_completed(
                engine=actual_engine,
                voice_id=voice_id,
                duration_ms=synth_ms,
                audio_bytes=len(wav),
                fallback=fell_back,
                message_id=msg_id,
            )
            actual_device = getattr(engine, "active_compute_device", None)
            compute_label = (" · " + actual_device.upper()) if isinstance(actual_device, str) and actual_device in ("cpu", "cuda", "directml") else ""
            self._emit(self.translate_status('Синтез {v0:.1f}s ({v1} байт)', 'Synthesis: {v0:.1f}s ({v1} bytes)').format(v0=synth_ms / 1000, v1=len(wav)) + compute_label, "info")
            if compute_label and getattr(self, "_last_compute_device", None) != actual_device:
                self._last_compute_device = actual_device
                try:
                    self._log.log("compute_backend", engine=self._engine_name, compute_device=actual_device)
                except AttributeError:
                    pass
            processing = time.perf_counter()
            # Desktop is the only caller that installs this hook. The live
            # scope must also be enabled in the plugin's own settings.
            if self._live_audio_processor is not None:
                try:
                    wav, processed, bypassed = await self._process_live_audio(wav)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    if stop.is_set() or self._thread_stop.is_set():
                        self._discard(msg_id, "stopped")
                        break
                    self._discard(msg_id, "processing_failed")
                    message = self.translate_status("Ошибка обработки звука.", "Audio processing failed.")
                    self._emit(message, "error")
                    if self._record_failure(RuntimeError(message), message):
                        break
                    continue
                if stop.is_set() or self._thread_stop.is_set():
                    self._discard(msg_id, "stopped")
                    break
                if processed and self._expired(msg_id):
                    self._discard(msg_id, "stale")
                    self._emit(self.translate_status("Фраза устарела при обработке.", "Phrase expired during processing."), "info")
                    continue
                if bypassed:
                    self._emit(self.translate_status("RVC недоступен. Использую исходный голос.", "RVC unavailable. Using original voice."), "info")
            if self._expired(msg_id):
                self._discard(msg_id, "stale")
                continue
            sequence += 1
            self._timing = {
                "queue_wait_ms": wait_ms,
                "synthesis_ms": synth_ms,
                "rvc_ms": monotonic_ms(processing),
                "sequence": sequence,
                "engine": actual_engine,
                "compute_device": actual_device if compute_label and isinstance(actual_device, str) else None,
            }
            self._arrival = received_at
            self._play_start = t_play = time.perf_counter()
            self._log.playback_started(
                device=self._device, fallback=fell_back, message_id=msg_id
            )
            clip_cancel = threading.Event()
            try:
                with self._pending_lock:
                    self._active_message_id = msg_id
                    self._clip_cancel = clip_cancel
                    if self._thread_stop.is_set():
                        clip_cancel.set()
                self._emit(f"▶ {user}: {text}", "playing")
                playback = asyncio.create_task(asyncio.to_thread(self._play_identified, wav, clip_cancel))
                try:
                    # Cancelling to_thread alone does not stop its native thread.
                    remaining = max(0, self._max_messages-played-1) if self._max_messages else 3
                    try:
                        await buffer.during(playback, msg_id, remaining, expected_author)
                    except Exception:
                        # A failed optimisation must never release the player early.
                        self._log.log("session_failure", stage="prefetch", engine=self._engine_name)
                    await asyncio.shield(playback)
                except asyncio.CancelledError:
                    # Keep session ownership until even a legacy injected player
                    # has actually returned; start() cannot overlap two players.
                    await asyncio.gather(playback, return_exceptions=True)
                    raise
            except _StageStopped:
                if stop.is_set() or self._thread_stop.is_set():
                    self._discard(msg_id, "stopped")
                    break
                self._previous_end = time.perf_counter()
                self._discard(msg_id, "skipped")
                self._emit(self.translate_status("⏭ Текущая фраза пропущена", "⏭ Current utterance skipped"),
                           "paused" if self.paused else "idle")
                continue
            except PerformanceUnavailable:
                self._discard(msg_id, "playback_failed")
                raise  # Explicit unavailable device is not a transient per-message error.
            except Exception as exc:
                # G4: a playback error also skips the message and continues. The
                # player already retries on the default device (step A1), so no
                # second retry is added here — the failure just feeds the counter.
                self._log.playback_failed(
                    error_type=type(exc).__name__,
                    device=self._device,
                    fallback=fell_back,
                    message_id=msg_id,
                )
                self._emit(self.translate_status('Воспроизведение не удалось: {v0}', 'Audio playback failed: {v0}').format(v0=type(exc).__name__), "error")
                self._discard(msg_id, "playback_failed")
                if self._record_failure(exc, self.translate_status("воспроизведение", "playback")):
                    break
                continue
            self._previous_end = time.perf_counter()
            self._log.log("stream_timing", message_id=msg_id, ready_count=self.ready_count, **self._timing)
            self._log.playback_completed(
                duration_ms=monotonic_ms(t_play), device=self._device,
                fallback=fell_back, message_id=msg_id,
            )
            if not stop.is_set() and not self._thread_stop.is_set():
                self._last_spoken_author = expected_author
            with self._pending_lock:
                self._played_history.append(PlayedMessage(
                    user, text, self._platform, msg_id, time.time()
                ))
            played += 1
            self._played = played
            # G4: a successful synth+play resets the consecutive-failure counter.
            self._consecutive_failures = 0
            self._drop_pending(msg_id)
            self._emit(self.translate_status('Пауза', 'Paused') if self.paused else self.translate_status('Ожидаю сообщение', 'Waiting for a message'), "paused" if self.paused else "idle")

        self._played = played
        if self._max_messages and played >= self._max_messages:
            self._emit(self.translate_status('Готово: озвучено {v0} сообщений', 'Done · messages read: {v0}').format(v0=played), "info")
            self._request_stop()
        return played

    def _synthesize(self, text: str, voice_id: str) -> SynthesisResult:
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
            silero = cast(_SileroVoiceEngine, engine)
            silero_kwargs: _SileroTuning = {**speak_kwargs}
            if self._allow_silero_typography(text, voice_id):
                silero_kwargs["allow_typographic_retry"] = True
            budget = self._synthesis_timeout_s
            if not silero.has_warm_worker and budget > 0:
                cold: Callable[[str], float] | None = getattr(silero, "cold_budget_seconds", None)
                planned = cold(voice_id) if callable(cold) else 45.0
                budget = max(45.0, min(180.0, float(planned)), budget)
            try:
                wav = _speak_timed(
                    lambda: silero.speak(text, voice_id, cancel_event=self._thread_stop, **silero_kwargs),
                    budget, engine=engine, cancel=self._thread_stop,
                )
            except (Timeout, _StageStopped):
                silero.cancel()
                raise
            return wav, False
        wav, fell_back = synthesize_with_fallback(
            engine, self._fallback_engine if self._engine_name == "edge" else None, text, voice_id,
            timeout_s=self._synthesis_timeout_s,
            model_prepare_timeout_s=self._model_prepare_timeout_s,
            cancel=self._thread_stop,
            **speak_kwargs,
        )
        if fell_back:
            self._emit(self.translate_status('Сеть недоступна — переключаюсь на Piper (fallback)', 'Network unavailable; switching to Piper'), "error")
        return wav, fell_back

    def _speak_kwargs(self, voice_id: str) -> _SpeechTuning:
        """Per-voice synthesis kwargs — ``speed`` only when a tuning is saved."""
        tuning = get_voice_tuning(voice_id)
        kwargs: _SpeechTuning = {}
        if abs(tuning.speed - DEFAULT_SPEED) > 1e-9:
            kwargs["speed"] = tuning.speed
        return kwargs

    async def _supervise(self, listener: _ChatSession, channel: str, stop: asyncio.Event) -> None:
        attempt = 0
        while not stop.is_set():
            self._emit(self.translate_status('Подключение к #{v0}…', 'Connecting to #{v0}…').format(v0=channel), "reconnecting" if attempt else "connecting")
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
                self._emit(self.translate_status('Не удалось подключиться: {v0} — повтор через {v1}с', 'Connection failed ({v0}); retrying in {v1}s').format(v0=type(exc).__name__, v1=delay), "reconnecting")
                try:
                    await asyncio.wait_for(stop.wait(), timeout=delay)
                except TimeoutError:
                    continue
                break
            self._emit(self.translate_status('Подключено: #{v0}', 'Connected: #{v0}').format(v0=channel), "connected")
            attempt = 0
            disconnected = asyncio.ensure_future(listener.wait_disconnected())
            stopped = asyncio.ensure_future(stop.wait())
            try:
                await asyncio.wait(
                    {disconnected, stopped}, return_when=asyncio.FIRST_COMPLETED
                )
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
            if self._platform == "youtube" and getattr(listener, "normal_end", False) is True:
                self._source_eof = True
                self._emit(self.translate_status("Эфир завершён. Дочитываю очередь.", "Stream ended. Finishing queued messages."), "info")
                queue = self._queue
                if queue is not None:
                    try:
                        queue.put_nowait(None)
                    except asyncio.QueueFull:
                        pass  # The worker stops once the closed input is empty.
                return
            self._emit(self.translate_status('Соединение потеряно — переподключаюсь…', 'Connection lost; reconnecting…'), "reconnecting")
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


def _default_engine(name: str) -> _SpeechEngine:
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


def build_listener(platform: str) -> TwitchListener | YouTubeListener:
    """Build the chat listener for ``platform`` (``"twitch"`` | ``"youtube"``).

    Unknown platforms fall back to Twitch, matching the historical default.
    """
    if (platform or "").lower() == "youtube":
        from lindoma.chat.listeners import YouTubeListener

        return YouTubeListener()
    from lindoma.chat.listeners import TwitchListener

    return TwitchListener()


def _default_listener(platform: str = "twitch") -> TwitchListener | YouTubeListener:
    return build_listener(platform)
