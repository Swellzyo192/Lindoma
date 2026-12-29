"""Simple-mode runtime: reads one chat aloud with one voice.

``SimpleModeController`` connects the parts and owns the session thread:

    chat listener -> filter -> queue (message_queue) -> synthesis (speech)
        -> effect (voice_effect) -> playback

It is headless: status arrives through ``on_status(text, kind)``, so the GUI can
marshal it onto the Qt thread.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import itertools
import threading
import time
import uuid
from typing import TYPE_CHECKING, Any, NamedTuple

from lindoma.chat.listeners import ChatEventListener, ChatMessage, clamp_text
from lindoma.chat.twitch_session import normalize_twitch_channel
from lindoma.chat.youtube_target import youtube_video_id
from lindoma.core import audio_devices, author_speech, focus_mode, waiting_groups
from lindoma.core.bounded import StageStoppedError
from lindoma.core.language import tr
from lindoma.core.latency import LatencySnapshot, StreamLatency
from lindoma.core.logger import get_logger, monotonic_ms
from lindoma.core.message_filters import (
    FilterSettings,
    MessageFilter,
    load_synthesis_timeout_s,
    skip_reason,
)
from lindoma.core.message_queue import (
    PauseClock,
    PendingMessage,
    PendingMessages,
    QueueItem,
    SpeechAhead,
    SpokenHistory,
    SpokenMessage,
    drain,
)
from lindoma.core.playback import Output, play
from lindoma.core.queue_settings import QueueSettings, load_queue_settings
from lindoma.core.speech import (
    DEFAULT_MODEL_PREP_TIMEOUT_S,
    DEFAULT_SYNTHESIS_TIMEOUT_S,
    FALLBACK_VOICE,
    Speaker,
    Speech,
)
from lindoma.core.speech_text import checked_prefix, spoken_text
from lindoma.core.text_limits import MAX_RAW_CHAT
from lindoma.core.voice_effect import EffectError, SessionEffect
from lindoma.core.voice_options import (
    CURATED_VOICES,
    DEFAULT_VOICE,
    VoiceOption,
    find_engine_name,
    list_voice_options,
    resolve_engine_name,
)
from lindoma.core.voice_settings import (
    VoiceTuning,
    get_voice_tuning,
    save_voice_tuning,
)
from lindoma.tts.silero_errors import SileroError
from lindoma.tts.silero_text import SileroInputError
from lindoma.voices.engines import ENGINES, EngineSpec
from lindoma.voices.model import VoiceSource

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

    from lindoma.core.waiting_groups import Arrival

__all__ = [
    "CURATED_VOICES",
    "DEFAULT_VOICE",
    "FALLBACK_VOICE",
    "PendingMessage",
    "SimpleModeController",
    "VoiceOption",
    "build_listener",
    "play_wav",
    "resolve_engine_name",
    "synthesize_with_fallback",
]

MAX_CONSECUTIVE_FAILURES = 3


def play_wav(
    wav_bytes: bytes,
    volume: float = 1.0,
    device: str | int | None = None,
    *,
    cancel: threading.Event | None = None,
    live_volume: Callable[[], float] | None = None,
    strict_device: bool = False,
) -> None:
    """Play a clip on a device without a session."""
    output = Output(
        device=device,
        volume=live_volume or (lambda: 1.0),
        cancel=cancel or threading.Event(),
        strict=strict_device,
    )
    play(wav_bytes, output, volume)


def synthesize_with_fallback(
    engine: Any,
    fallback_engine: Any,
    text: str,
    voice_id: str,
    fallback_voice: str = FALLBACK_VOICE,
    timeout_s: float = DEFAULT_SYNTHESIS_TIMEOUT_S,
    *,
    model_prepare_timeout_s: float = DEFAULT_MODEL_PREP_TIMEOUT_S,
    speed: float = 1.0,
) -> tuple[bytes, bool]:
    """Synthesize with a cloud engine; return the WAV and whether the fallback spoke."""
    speaker = Speaker(
        ENGINES["edge"],
        engine,
        voice_id,
        fallback_engine=fallback_engine,
        fallback_voice=fallback_voice,
        synthesis_timeout_s=timeout_s,
        loading_timeout_s=model_prepare_timeout_s,
    )
    speech = speaker.synthesize(text, speed)
    return speech.wav, speech.fell_back


def _message_ids() -> Iterator[str]:
    session_id = uuid.uuid4().hex[:8]
    for number in itertools.count(1):
        yield f"{session_id}:{number}"


class _Admission(NamedTuple):
    focus: focus_mode.FocusSettings
    group_revision: int
    arrived: float


class SimpleModeController:
    """Drives the simple mode: one chat channel -> one voice -> audio out.

    Thread model: ``start()`` spawns a daemon thread running its own asyncio
    loop; ``stop()`` is safe from any thread (it schedules the stop on the
    loop and joins the thread). Status is pushed to ``on_status(text, kind)``
    where kind is one of ``info`` / ``error`` / ``playing`` / ``stopped``. A ``warning``
    lasts until the next one; an empty text removes it.
    """

    strict_device = False
    describe_error: Callable[[BaseException], str] = str
    _sound_delay_s: float | None = None

    def __init__(
        self,
        *,
        engines: dict[str, Any] | None = None,
        fallback_engine: Any = None,
        listener_factory: Callable[[], Any] | None = None,
        player: Callable[..., None] | None = None,
        on_status: Callable[[str, str], None] | None = None,
        max_messages: int = 0,
        max_text: int | None = None,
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
        self._player = player
        self.on_status = on_status
        self._max_messages = max_messages
        self._max_text = max_text
        self._queue_settings = QueueSettings()
        self._max_consecutive_failures = max_consecutive_failures
        self._consecutive_failures = 0
        self._join_timeout = join_timeout
        self._reconnect_delay = reconnect_delay
        self._list_devices = list_devices or audio_devices.list_output_devices
        self._filter_settings = filter_settings
        self._synthesis_timeout_s = (
            synthesis_timeout_s if synthesis_timeout_s is not None else load_synthesis_timeout_s()
        )
        self._model_prepare_timeout_s = model_prepare_timeout_s
        self._clock = clock
        self._platform = (platform or "twitch").lower()
        self._log = get_logger("runtime")
        self._run_started_at: float | None = None
        self._current_channel: str = ""
        self._filter = MessageFilter(
            filter_settings or FilterSettings(), clock, platform=self._platform
        )

        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread_stop = threading.Event()
        self._asyncio_stop: asyncio.Event | None = None
        self._queue: asyncio.Queue[QueueItem | None] | None = None
        self._engine_name = "piper"
        self._voice_id = DEFAULT_VOICE
        self._voice_registry: Any = None
        self._live_edge_ids: frozenset[str] = frozenset()
        self._volume = 1.0
        self._device: str | int | None = None
        self._played = 0
        self._error: BaseException | None = None
        self._stop_requested = False
        self._dropped = 0
        self._dropped_by_reason: dict[str, int] = {}
        self._message_ids = _message_ids()
        self._last_message_at: float | None = None
        self._idle_emitted = False
        self._init_queue()

    def _init_queue(self) -> None:
        self._latency = StreamLatency()
        self._messages = PendingMessages()
        self._focus_lock = threading.Lock()
        self._focus = focus_mode.FocusSettings()
        self._authors = author_speech.AuthorAnnouncements(author_speech.AuthorMode.NEVER)
        self._history = SpokenHistory()
        self._pause_clock = PauseClock()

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
        return self._messages.playing_id

    @property
    def inflight_message(self) -> PendingMessage | None:
        """Current synthesis/playback item, even if the waiting queue was cleared."""
        return self._messages.inflight

    def skip_waiting(self, message_id: str) -> bool:
        """Remove exactly the displayed waiting item; never reserve a future skip."""
        removed = self._messages.remove_waiting(message_id)
        if removed:
            self._latency.remove_waiting()
        return removed

    @property
    def volume(self) -> float:
        return self._volume

    @property
    def paused(self) -> bool:
        """True while the worker is held between messages."""
        return self._pause_clock.paused

    @property
    def pending_messages(self) -> list[PendingMessage]:
        """Snapshot in enqueue order; may include the current utterance."""
        return self._messages.snapshot()

    @property
    def pending_count(self) -> int:
        return self._messages.pending_count

    @property
    def spoken_history(self) -> list[SpokenMessage]:
        """Snapshot, the oldest first; it survives a restart of the session."""
        return self._history.snapshot()

    @property
    def drop_counts(self) -> dict[str, int]:
        """Count the messages of this session that were not spoken, by reason."""
        return dict(self._dropped_by_reason)

    def latency_snapshot(self) -> LatencySnapshot:
        return self._latency.snapshot()

    @property
    def sound_delay_s(self) -> float | None:
        """Time from the last spoken message to its sound, without pauses and voice loading."""
        return self._sound_delay_s

    def clear_spoken_history(self) -> None:
        self._history.clear()

    @property
    def error(self) -> BaseException | None:
        return self._error

    def list_voices(self) -> list[VoiceOption]:
        """List Edge voices and the installed local ones without a network request."""
        live = (
            self._voice_registry.get_voices_by_source(VoiceSource.EDGE)
            if self._voice_registry is not None
            else ()
        )
        live_edge = {voice.id: voice for voice in live}
        self._live_edge_ids = frozenset(live_edge)
        return list_voice_options(live_edge, self._engine_ready)

    def _engine_ready(self, name: str) -> bool:
        try:
            engine = self._engines.get(name) or _default_engine(name)
            return bool(engine.is_ready())
        except (ImportError, OSError):
            return False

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
        self._pause_clock.pause()
        self._emit(
            tr(
                "Пауза: следующее сообщение не будет запущено",
                "The queue is paused: the next message waits",
            ),
            "paused",
        )

    def resume(self) -> None:
        """Release the worker held by :meth:`pause`."""
        self._pause_clock.resume()
        self._emit(tr("Возобновлено", "Resumed"), "playing" if self.active_message_id else "idle")

    def skip(self, message_id: str) -> bool:
        """Drop the message if it is being synthesized or played; the next one follows.

        False, and nothing happens, for any other message: a late or a double
        click never reaches the message after it.
        """
        return self._messages.cancel(message_id)

    def clear(self) -> None:
        """Drop awaiting work; do not interrupt synthesis or playback already started."""
        queue = self._queue
        if queue is None or not self._call_in_loop(self._clear_queue, queue):
            self._discard_waiting()

    def voice_tuning(self, voice_id: str) -> VoiceTuning:
        """Return the persisted per-voice volume/speed for ``voice_id``."""
        return get_voice_tuning(voice_id)

    def set_voice_tuning(self, voice_id: str, volume: float, speed: float) -> VoiceTuning:
        """Persist per-voice volume/speed; applied at the next synth/play."""
        saved = save_voice_tuning(voice_id, volume, speed)
        self._messages.invalidate_groups()
        return saved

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
        :func:`sounddevice.play` call.
        """
        channel = (channel or "").lstrip("#").strip()
        if not channel:
            raise ValueError("Channel is empty")
        if self.running:
            raise RuntimeError("Simple mode is already running")

        if platform is not None:
            self._platform = platform.lower()
        channel = _chat_target(channel, self._platform)
        self._filter = MessageFilter(self._filter_settings, self._clock, platform=self._platform)
        self._stop_requested = False
        self._final_status = tr("Остановлено", "Stopped")
        self._thread_stop.clear()
        self._error = None
        self._consecutive_failures = 0
        self._reset_session_stats()
        self._queue_settings = load_queue_settings()
        self._load_admission_settings()
        self._effect = SessionEffect(self._report_effect)
        self._messages.reset()
        self._voice_id = voice_id
        self._engine_name = self._resolve_engine(voice_id)
        self._device = self._resolve_output_device(device)

        for name in ("piper", self._engine_name):
            self._create_engine(name)
        if self._engine_spec.packaged:
            self._engines[self._engine_name].ensure_voice(voice_id)
        if self._fallback_engine is None:
            self._fallback_engine = self._engines["piper"]

        self._emit(
            tr(f"Запуск: #{channel}, голос {voice_id}", f"Starting: #{channel}, voice {voice_id}"),
            "info",
        )
        self._thread = threading.Thread(
            target=self._thread_main,
            args=(channel, voice_id),
            name="lindoma-simple-mode",
            daemon=True,
        )
        self._thread.start()

    def _reset_session_stats(self) -> None:
        self._played = 0
        self._dropped = 0
        self._dropped_by_reason = {}
        self._sound_delay_s = None
        self._latency = StreamLatency()
        self._pause_clock = PauseClock()

    def stop(self, timeout: float | None = None) -> None:
        """Request stop and wait up to the timeout; running stays true while draining."""
        self._stop_requested = True
        self._cancel_work()
        engine = self._engines.get(self._engine_name)
        if self._engine_spec.own_process and engine is not None:
            engine.cancel()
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
                raise ValueError(
                    tr(
                        f"Устройство «{name}» недоступно. Выберите другой выход.",
                        f'The device "{name}" is unavailable. Choose another output.',
                    )
                )
            self._emit(
                tr(
                    f"Устройство «{name}» пропало — воспроизвожу на default",
                    f'The device "{name}" is gone, playing on the system default',
                ),
                "error",
            )
            return None
        index = audio_devices.resolve_device_index(name, devices)
        return index if index is not None else resolved

    @property
    def _engine_spec(self) -> EngineSpec:
        return ENGINES[self._engine_name]

    def _resolve_engine(self, voice_id: str) -> str:
        return find_engine_name(voice_id, self._live_edge_ids)

    def _play_current(self, wav: bytes, cancel: threading.Event, received_at: float) -> None:
        """Play on the selected output, or through the injected player.

        An injected player takes ``(wav, volume)`` and optionally the device.
        """
        voice_gain = get_voice_tuning(self._voice_id).volume
        if self._thread_stop.is_set():
            raise StageStoppedError
        player = self._player
        if player is None:
            play(wav, self._native_output(cancel, received_at), voice_gain)
            return
        try:
            params = list(inspect.signature(player).parameters.values())
        except (TypeError, ValueError):
            params = []
        wants_device = len(params) >= 3 or any(
            p.kind is inspect.Parameter.VAR_POSITIONAL or p.kind is inspect.Parameter.VAR_KEYWORD
            for p in params
        )
        volume = self._volume * voice_gain
        if wants_device:
            player(wav, volume, self._device)
        else:
            player(wav, volume)

    def _native_output(self, cancel: threading.Event, received_at: float) -> Output:
        started = time.perf_counter()
        first_written = False
        message = self._messages.inflight
        arrived_at = message.arrived_at if message is not None else None

        def note_delay() -> None:
            self._sound_delay_s = self._pause_clock.now() - received_at

        def note_first_write() -> None:
            nonlocal first_written
            if not first_written:
                first_written = True
                self._latency.observe("first_write", monotonic_ms(started))
                if arrived_at is not None:
                    self._latency.observe("intake_to_write", (time.monotonic() - arrived_at) * 1000)

        return Output(
            device=self._device,
            volume=lambda: self._volume,
            cancel=cancel,
            strict=self.strict_device,
            started=note_delay,
            first_write=note_first_write,
        )

    def _clear_queue(self, queue: asyncio.Queue[QueueItem | None]) -> None:
        """Publish the clear on the owner loop, including the item held by a paused worker."""
        if self._queue is not queue:
            return
        self._discard_waiting()
        drain(queue)

    def _discard_waiting(self) -> None:
        for message_id in self._messages.clear():
            self._note_drop("cleared", "", "", message_id=message_id)

    def _stop_reason(self) -> str:
        """Why the session ended — for the session_stopped event."""
        if self._error is not None:
            return "error"
        if self._stop_requested:
            return "user"
        return "completed"

    def _cancel_work(self) -> None:
        self._thread_stop.set()
        self._messages.cancel_inflight()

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

    def _record_failure(self, exc: BaseException, what: str) -> None:
        """Stop the stream after N failures in a row; only a played message resets them."""
        self._consecutive_failures += 1
        self._dropped += 1
        self._count_drop("failed")
        limit = self._max_consecutive_failures
        if limit and self._consecutive_failures >= limit:
            self._error = exc
            self._emit(
                tr(
                    f"Сбоев подряд: {limit} из {limit} ({what}) — останавливаю озвучку",
                    f"{limit} failures in a row ({what}), stopping the speech",
                ),
                "error",
            )
            self._request_stop()

    def _thread_main(self, channel: str, voice_id: str) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        self._speech = SpeechAhead(self._prepare_speech)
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
                self._messages.reset()
                self._queue = self._asyncio_stop = None
                self._emit(self._final_status, "stopped")
                if self._error is not None:
                    self._emit(
                        tr(
                            f"Ошибка: {self.describe_error(self._error)}",
                            f"Error: {self.describe_error(self._error)}",
                        ),
                        "error",
                    )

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
        queue: asyncio.Queue[QueueItem | None] = asyncio.Queue(maxsize=self._queue_settings.size)
        self._queue = queue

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
            await asyncio.wait({worker_task, supervise_task}, return_when=asyncio.FIRST_COMPLETED)
            await self._finish_run(queue, worker_task, supervise_task, stop)
        except Exception as exc:
            self._error = exc
            raise
        finally:
            # Release any default-executor thread waiting on bounded daemon
            # work, even if a listener failure (rather than Stop) ended the run.
            self._cancel_work()
            if self._engine_spec.own_process:
                self._engines[self._engine_name].close()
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
            self.flush_latency_summary()
            self._log.session_stopped(
                channel=channel,
                voice=voice_id,
                platform=self._platform,
                reason=self._stop_reason(),
                played=self._played,
            )

    async def _finish_run(
        self,
        queue: asyncio.Queue[QueueItem | None],
        worker: asyncio.Task[None],
        chat: asyncio.Task[None],
        stop: asyncio.Event,
    ) -> None:
        """Raise the failure of the first task that ended; speak the rest of a broadcast."""
        if chat.done():
            await chat
        if worker.done():
            await worker
        elif not stop.is_set():
            await self._speak_rest(queue, worker)

    async def _speak_rest(
        self, queue: asyncio.Queue[QueueItem | None], worker: asyncio.Task[None]
    ) -> None:
        """Let the worker finish the queue of a broadcast that is over."""
        self._emit(
            tr(
                "Трансляция завершена, дочитываю очередь",
                "The broadcast is over, reading the rest of the queue",
            ),
            "info",
        )
        end_mark = asyncio.create_task(queue.put(None))
        try:
            await worker
        finally:
            end_mark.cancel()
        if not self._stop_requested:
            self._final_status = tr("Трансляция завершена", "The broadcast is over")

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
                messages_processed=self._played + self._dropped,
                uptime_s=monotonic_ms(self._run_started_at or time.perf_counter()) / 1000.0,
                dropped_by_reason=dict(self._dropped_by_reason),
            )
            self.flush_latency_summary()
            if self._last_message_at is not None and not self._idle_emitted:
                silent = time.perf_counter() - self._last_message_at
                if silent >= 120.0:
                    self._idle_emitted = True
                    self._log.chat_idle(self._current_channel or "?", silent)

    def flush_latency_summary(self) -> None:
        snapshot = self._latency.snapshot()
        for stage, timing in snapshot.stages.items():
            self._log.log(
                "stream_latency_summary",
                stage=stage,
                samples=timing.samples,
                p50_ms=round(timing.p50_ms, 2),
                p95_ms=round(timing.p95_ms, 2),
            )
        self._log.log(
            "stream_turn_summary",
            cancelled_turns=snapshot.cancelled_turns,
            removed_waiting=snapshot.removed_waiting,
        )

    def _count_drop(self, reason: str) -> None:
        self._dropped_by_reason[reason] = self._dropped_by_reason.get(reason, 0) + 1

    def _note_drop(
        self,
        reason: str,
        user: str,
        text: str,
        queue_size: int | None = None,
        message_id: str | None = None,
    ) -> None:
        """Count and log one dropped message. Never raises."""
        self._count_drop(reason)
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

    def _load_admission_settings(self) -> None:
        self._authors = author_speech.AuthorAnnouncements.from_settings(self._filter)
        self.set_focus(focus_mode.load())

    def set_focus(self, policy: focus_mode.FocusSettings) -> None:
        with self._focus_lock:
            self._focus = policy
            self._messages.invalidate_groups()

    def _admission(self) -> _Admission:
        with self._focus_lock:
            return _Admission(self._focus, self._messages.group_revision, time.monotonic())

    def _handler_closed(self, queue: asyncio.Queue[QueueItem | None], *, owned: bool) -> bool:
        return owned and (self._queue is not queue or self._thread_stop.is_set())

    def _make_handler(self, queue: asyncio.Queue[QueueItem | None]) -> Callable[..., None]:
        session_queue = self._queue is queue

        strict = self._group_filter()

        def put(msg: ChatMessage, admission: _Admission) -> None:
            if self._handler_closed(queue, owned=session_queue):
                return
            text = self._filter_text(msg.user, msg.message, focus=admission.focus)
            if text is not None:
                group = self._group_for(msg, text, strict, admission)
                self._enqueue(queue, msg.user, text, group, arrived_at=admission.arrived)
            self._latency.observe("intake", (time.monotonic() - admission.arrived) * 1000)

        def handler(msg: ChatMessage) -> None:
            if self._handler_closed(queue, owned=session_queue):
                return
            if len(msg.message) > MAX_RAW_CHAT:
                self._note_drop("input_length", "", "")
                return
            admission = self._admission()
            if not self._call_in_loop(put, msg, admission) and not session_queue:
                put(msg, admission)

        return handler

    def _group_filter(self) -> MessageFilter | None:
        return (
            self._filter.without_replacements()
            if self._queue_settings.group_duplicates
            and self._authors.mode == author_speech.AuthorMode.NEVER
            else None
        )

    def _group_for(
        self, msg: ChatMessage, text: str, strict: MessageFilter | None, admission: _Admission
    ) -> Arrival | None:
        if strict is None or text != msg.message or "@" in text:
            return None
        try:
            spoken = spoken_text(text, self._engine_name, self._voice_id, strict)
        except SileroInputError:
            return None
        return waiting_groups.arrival(msg, spoken, admission.arrived, admission.group_revision)

    def _call_in_loop(self, callback: Callable[..., None], *args: object) -> bool:
        """Schedule the call on the session loop; False when no session runs."""
        loop = self._loop
        if loop is None or not loop.is_running():
            return False
        try:
            loop.call_soon_threadsafe(callback, *args)
        except RuntimeError:  # the session ended meanwhile
            return False
        return True

    def _filter_text(
        self, user: str, message: str, *, focus: focus_mode.FocusSettings | None = None
    ) -> str | None:
        """Return the text to speak, or None for junk and spam."""
        limit = self._max_text or self._filter.settings.stream_text_limit
        if len(message) > MAX_RAW_CHAT:
            self._note_drop("input_length", "", "")
            return None
        text = clamp_text(message, MAX_RAW_CHAT)
        if not text:
            return None
        return self._admit_text(user, text, limit, focus)

    def _admit_text(
        self, user: str, text: str, limit: int, focus: focus_mode.FocusSettings | None
    ) -> str | None:
        decision = self._filter.check(user, text)
        if decision.action == "skip":
            shown = clamp_text(text, limit)
            self._note_drop(decision.reason_code, user, shown)
            self._emit(
                tr(
                    f"отфильтровано ({decision.reason}): {user}: {shown}",
                    f"skipped ({decision.reason}): {user}: {shown}",
                ),
                "info",
            )
            return None
        if focus is not None and not focus_mode.matches(text, focus, self._platform):
            self._note_drop("focus_filtered", "", "")
            return None
        try:
            prefix = checked_prefix(decision.text, limit, self._filter)
        except SileroInputError as exc:
            self._note_drop(exc.code, user, clamp_text(text, limit))
            return None
        self._filter.mark_seen(user)
        return prefix

    def _enqueue(
        self,
        queue: asyncio.Queue[QueueItem | None],
        user: str,
        text: str,
        group: Arrival | None = None,
        *,
        arrived_at: float | None = None,
    ) -> None:
        """Add the message; a full queue loses its oldest one."""
        msg_id = next(self._message_ids)
        received_at = self._pause_clock.now()
        if group is not None and self._messages.join_group(
            group,
            self._queue_settings.group_window_s,
            received_at,
            self._filter.settings.max_message_age_s,
        ):
            self._note_drop("duplicate_grouped", "", "", queue.qsize(), msg_id)
            return
        if queue.full():
            self._drop_removed(queue)
        dropped = queue.get_nowait() if queue.full() else None
        if dropped is not None:
            self._note_drop(
                "queue_full",
                dropped.user,
                dropped.text,
                queue.qsize(),
                message_id=dropped.message_id,
            )
            self._messages.discard(dropped.message_id)
        queue.put_nowait(QueueItem(user, text, msg_id, received_at))
        self._messages.add(
            PendingMessage(
                user, text, platform=self._platform, message_id=msg_id, arrived_at=arrived_at
            )
        )
        if group is not None:
            self._messages.add_group(group, msg_id, received_at)
        self._prepare_next()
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

    def _drop_removed(self, queue: asyncio.Queue[QueueItem | None]) -> None:
        """Free the places of the messages the user removed."""
        for _place in range(queue.qsize()):
            item = queue.get_nowait()
            if item is None or item.message_id in self._messages:
                queue.put_nowait(item)

    @property
    def _limit_reached(self) -> bool:
        return bool(self._max_messages) and self._played >= self._max_messages

    def _prepare_next(self) -> None:
        if not self._queue_settings.prepare_ahead:
            return
        # Without an active playback the worker may be loading the voice on this engine.
        last = self._max_messages and self._played + 1 >= self._max_messages
        if last or self.paused or self.active_message_id is None or self._speech.occupied:
            return
        message = self._messages.next_waiting()
        if message is not None:
            utterance = self._utterance(message.user, message.message, self._authors.projected)
            self._speech.prepare(message.message_id, utterance.text)

    def _utterance(self, user: str, text: str, previous: str | None) -> author_speech.Utterance:
        limit = self._max_text or self._filter.settings.stream_text_limit
        target = author_speech.SpeechTarget(self._engine_name, self._voice_id, limit)
        return self._authors.utterance(text, user, previous, target)

    def _report_synthesis(self, voice_id: str, message_id: str, speech: Speech) -> None:
        self._latency.observe("synthesis", speech.synth_ms)
        if speech.fell_back:
            self._emit(
                tr(
                    "Сеть недоступна — переключаюсь на Piper (fallback)",
                    "No connection to the cloud voice, speaking with Piper",
                ),
                "error",
            )
        self._log.synthesis_completed(
            engine="piper" if speech.fell_back else self._engine_name,
            voice_id=voice_id,
            duration_ms=speech.synth_ms,
            audio_bytes=len(speech.wav),
            fallback=speech.fell_back,
            message_id=message_id,
        )
        self._emit(
            tr(
                f"Синтез {speech.synth_ms / 1000:.1f}s ({len(speech.wav)} байт)",
                f"Synthesis {speech.synth_ms / 1000:.1f}s ({len(speech.wav)} bytes)",
            ),
            "info",
        )

    async def _worker(
        self, queue: asyncio.Queue[QueueItem | None], voice_id: str, stop: asyncio.Event
    ) -> None:
        if not await self._load_voice(voice_id):
            return
        ready_at = self._pause_clock.now()
        while not (stop.is_set() or self._thread_stop.is_set() or self._limit_reached):
            item = await queue.get()
            if item is None:
                break
            # Waiting for the voice to load does not age a message.
            item = item._replace(received_at=max(item.received_at, ready_at))
            cancel = await self._wait_turn(item, queue, stop)
            spoken = skipped = False
            if cancel is not None:
                spoken = await self._observed_turn(item, voice_id, cancel)
                skipped = not spoken and cancel.is_set() and not self._thread_stop.is_set()
            self._messages.discard(item.message_id)
            if spoken or skipped:
                self._finish_turn(item, skipped=skipped)
            if spoken:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), self._queue_settings.pause_s)
        if self._limit_reached:
            self._emit(
                tr(
                    f"Готово: озвучено {self._played} сообщений",
                    f"Done: {self._played} messages spoken",
                ),
                "info",
            )
            self._request_stop()

    async def _observed_turn(self, item: QueueItem, voice_id: str, cancel: threading.Event) -> bool:
        self._latency.observe("turn_wait", (self._pause_clock.now() - item.received_at) * 1000)
        spoken = False
        try:
            spoken = await self._speak(item, voice_id, cancel)
            return spoken
        finally:
            if not spoken and cancel.is_set():
                self._latency.cancel_turn()

    def _finish_turn(self, item: QueueItem, *, skipped: bool) -> None:
        if skipped:
            self._note_drop("skipped", item.user, item.text, message_id=item.message_id)
            self._emit(tr(f"⏭ пропущено: {item.user}", f"⏭ skipped: {item.user}"), "info")
        self._emit(
            tr("Пауза", "Paused")
            if self.paused
            else tr("Ожидаю сообщение", "Waiting for a message"),
            "paused" if self.paused else "idle",
        )

    async def _load_voice(self, voice_id: str) -> bool:
        """Load the voice; False when the session was stopped meanwhile."""
        speaker = self._speaker(voice_id)
        await asyncio.to_thread(speaker.wait_until_idle)
        if not speaker.needs_loading:
            self._emit(
                tr(f"Голос {voice_id} (Edge TTS, облачный)", f"Voice {voice_id} (Edge TTS, cloud)"),
                "info",
            )
            return True
        self._emit(tr(f"Загрузка голоса {voice_id}…", f"Loading the voice {voice_id}…"), "info")
        started = time.perf_counter()
        try:
            await asyncio.to_thread(speaker.load)
        except StageStoppedError:
            return False
        except Exception as exc:
            self._log.synthesis_failed(error_type=_error_type(exc), engine=self._engine_name)
            raise
        self._latency.observe("voice_load", monotonic_ms(started))
        took = f"{voice_id} ({time.perf_counter() - started:.1f}s)"
        self._emit(tr(f"Голос готов: {took}", f"The voice is ready: {took}"), "info")
        return True

    async def _wait_turn(
        self, item: QueueItem, queue: asyncio.Queue[QueueItem | None], stop: asyncio.Event
    ) -> threading.Event | None:
        """Hold the message during a pause; None when it must not be spoken.

        The returned event cancels this message only.
        """
        # The user can remove a message that the paused worker already holds.
        while (
            self.paused
            and item.message_id in self._messages
            and not stop.is_set()
            and not self._thread_stop.is_set()
        ):
            await asyncio.sleep(0.1)
        if stop.is_set() or self._thread_stop.is_set() or item.message_id not in self._messages:
            return None
        age_s = self._pause_clock.now() - item.received_at
        max_age = self._filter.settings.max_message_age_s
        if 0 < max_age < age_s:
            self._note_drop(
                "stale", item.user, item.text, queue.qsize(), message_id=item.message_id
            )
            self._emit(
                tr(
                    f"⏱ устарело ({age_s:.1f}s > {max_age:.0f}s): {item.user}",
                    f"⏱ too old ({age_s:.1f}s > {max_age:.0f}s): {item.user}",
                ),
                "info",
            )
            return None
        return self._messages.claim(item.message_id)

    async def _speak(self, item: QueueItem, voice_id: str, cancel: threading.Event) -> bool:
        """Synthesize and play one message; False when it was not played."""
        self._emit(f"{item.user}: {item.text}", "info")
        self._log.synthesis_started(
            engine=self._engine_name, voice_id=voice_id, message_id=item.message_id
        )
        try:
            utterance = self._utterance(item.user, item.text, self._authors.completed)
            speech = await self._speech.take(item.message_id, utterance.text)
        except StageStoppedError:
            return False
        except SileroInputError as exc:
            self._note_drop(exc.code, item.user, item.text, message_id=item.message_id)
            self._emit(
                tr("отфильтровано", "skipped") + f" ({skip_reason(exc.code)}): {item.user}", "info"
            )
            return False
        except Exception as exc:
            self._log.synthesis_failed(
                error_type=_error_type(exc),
                fallback_to=getattr(self._fallback_engine, "name", None)
                if self._engine_spec.cloud
                else None,
                engine=self._engine_name,
                message_id=item.message_id,
            )
            self._emit(
                tr(
                    f"Синтез не удался: {self.describe_error(exc)}",
                    f"Synthesis failed: {self.describe_error(exc)}",
                ),
                "error",
            )
            self._record_failure(exc, tr("синтез", "synthesis"))
            return False
        self._report_synthesis(voice_id, item.message_id, speech)
        self._authors.projected = utterance.after
        if cancel.is_set() or not await self._play(item, speech, cancel):
            return False
        self._authors.completed = utterance.after
        return True

    async def _play(self, item: QueueItem, speech: Speech, cancel: threading.Event) -> bool:
        started = time.perf_counter()
        self._log.playback_started(
            device=self._device, fallback=speech.fell_back, message_id=item.message_id
        )
        self._messages.playing_id = item.message_id
        self._emit(f"▶ {item.user}: {item.text}", "playing")
        try:
            self._prepare_next()
            await self._play_to_end(speech.wav, cancel, item.received_at)
        except StageStoppedError:
            return False
        except Exception as exc:
            self._log.playback_failed(
                error_type=type(exc).__name__,
                device=self._device,
                fallback=speech.fell_back,
                message_id=item.message_id,
            )
            self._emit(tr(f"Воспроизведение не удалось: {exc}", f"Playback failed: {exc}"), "error")
            self._record_failure(exc, tr("воспроизведение", "playback"))
            return False
        if cancel.is_set() or self._thread_stop.is_set():
            return False
        duration_ms = monotonic_ms(started)
        self._latency.observe("playback", duration_ms)
        self._log.playback_completed(
            duration_ms=duration_ms,
            device=self._device,
            fallback=speech.fell_back,
            message_id=item.message_id,
        )
        self._history.add(
            self._messages.inflight
            or PendingMessage(item.user, item.text, self._platform, message_id=item.message_id)
        )
        self._played += 1
        self._consecutive_failures = 0
        return True

    async def _play_to_end(self, wav: bytes, cancel: threading.Event, received_at: float) -> None:
        """Play the clip; a cancelled session still waits, so two players never overlap."""
        playback = asyncio.create_task(
            asyncio.to_thread(self._play_current, wav, cancel, received_at)
        )
        try:
            await asyncio.shield(playback)
        except asyncio.CancelledError:
            await asyncio.gather(playback, return_exceptions=True)
            raise
        finally:
            self._messages.playing_id = None

    def _create_engine(self, name: str) -> None:
        if name not in self._engines:
            self._engines[name] = _default_engine(name)

    def test_speaker(self, voice_id: str, cancel: threading.Event) -> Speaker:
        """Speak without a session, on its engines: a model is loaded once for both.

        There is no fallback voice, so a test never passes with another one.
        """
        name = self._resolve_engine(voice_id)
        self._create_engine(name)
        return Speaker(
            ENGINES[name],
            self._engines[name],
            voice_id,
            synthesis_timeout_s=self._synthesis_timeout_s,
            loading_timeout_s=self._model_prepare_timeout_s,
            cancel=cancel,
        )

    def _speaker(self, voice_id: str) -> Speaker:
        return Speaker(
            self._engine_spec,
            self._engines[self._engine_name],
            voice_id,
            fallback_engine=self._fallback_engine,
            synthesis_timeout_s=self._synthesis_timeout_s,
            loading_timeout_s=self._model_prepare_timeout_s,
            cancel=self._thread_stop,
        )

    def _synthesize(self, text: str, voice_id: str) -> Speech:
        text = spoken_text(text, self._engine_name, voice_id, self._filter)
        return self._speaker(voice_id).synthesize(text)

    def _prepare_speech(self, message_id: str, text: str) -> Speech:
        speech = self._synthesize(text, self._voice_id)

        def cancelled() -> bool:
            return self._thread_stop.is_set() or not self._messages.wanted(message_id)

        return speech._replace(wav=self._effect.apply(speech.wav, cancelled))

    def _report_effect(self, failure: EffectError | None) -> None:
        self._emit(self.describe_error(failure) if failure else "", "warning")

    async def _supervise(self, listener: Any, channel: str, stop: asyncio.Event) -> None:
        attempt = 0
        while not stop.is_set():
            self._emit(
                tr(f"Подключение к #{channel}…", f"Connecting to #{channel}…"),
                "reconnecting" if attempt else "connecting",
            )
            try:
                await listener.connect(channel)
            except RuntimeError:
                raise  # credentials / bad channel — fatal
            except Exception as exc:
                attempt += 1
                # A finished stream or broken ID never recovers on retry.
                if self._platform == "youtube" and attempt >= 3:
                    raise RuntimeError(
                        tr(
                            "YouTube: 3 попытки не помогли — стрим завершён или ID битый",
                            "YouTube: 3 attempts failed, the stream is over or the ID is wrong",
                        )
                    ) from exc
                delay = min(self._reconnect_delay * 2 ** (attempt - 1), 30.0)
                self._log.reconnect_attempt(
                    platform=self._platform,
                    attempt=attempt,
                    reason=type(exc).__name__,
                    backoff_s=delay,
                )
                self._emit(
                    tr(
                        f"Не удалось подключиться: {exc} — повтор через {delay}с",
                        f"Could not connect: {exc}, trying again in {delay}s",
                    ),
                    "reconnecting",
                )
                try:
                    await asyncio.wait_for(stop.wait(), timeout=delay)
                except TimeoutError:
                    continue
                break
            self._emit(tr(f"Подключено: #{channel}", f"Connected: #{channel}"), "connected")
            attempt = 0
            broadcast_over = await _until_disconnected(listener.wait_disconnected(), stop)
            if stop.is_set() or broadcast_over:
                break
            # E.g. a revoked chat subscription: reconnecting would loop on 401.
            fatal = getattr(listener, "fatal_disconnect_reason", None)
            if fatal:
                raise RuntimeError(fatal)
            self._emit(
                tr(
                    "Соединение потеряно — переподключаюсь…",
                    "The connection is lost, reconnecting…",
                ),
                "reconnecting",
            )
            attempt += 1
            delay = min(self._reconnect_delay * 2 ** (attempt - 1), 30.0)
            self._log.reconnect_attempt(
                platform=self._platform,
                attempt=attempt,
                reason="disconnected",
                backoff_s=delay,
            )
            await asyncio.sleep(delay)


async def _until_disconnected(connection: Awaitable[object], stop: asyncio.Event) -> bool:
    """Wait for the end of the connection or of the session; True when the broadcast is over."""
    disconnected = asyncio.ensure_future(connection)
    stopped = asyncio.ensure_future(stop.wait())
    try:
        await asyncio.wait({disconnected, stopped}, return_when=asyncio.FIRST_COMPLETED)
        return disconnected.done() and bool(disconnected.result())
    finally:
        disconnected.cancel()
        stopped.cancel()
        await asyncio.gather(disconnected, stopped, return_exceptions=True)


def _error_type(exc: Exception) -> str:
    return exc.code if isinstance(exc, SileroError) else type(exc).__name__


def _default_engine(name: str) -> Any:
    return ENGINES[name].create(None)


def _chat_target(text: str, platform: str) -> str:
    """Return the channel or the video id from a name or a pasted link."""
    return youtube_video_id(text) if platform == "youtube" else normalize_twitch_channel(text)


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
