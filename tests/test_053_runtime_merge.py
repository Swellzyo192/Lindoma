"""M1 regressions against the real controller, offline synthetic endpoints/player."""
from __future__ import annotations

import asyncio
import threading
import time
from datetime import datetime, UTC
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from lindoma.chat.listeners import ChatEventListener, ChatMessage, YouTubeListener
from lindoma.chat.youtube_target import youtube_video_id
from lindoma.core.diagnostics import _safe_event
from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import SimpleModeController, DEFAULT_VOICE
from lindoma.core.stream_buffer import AgeClock, SpeechBuffer, StreamOptions


def wait(predicate, seconds=4):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError("timed out")


class Listener:
    def __init__(self):
        self.connected = False
        self.normal_end = False
        self.fatal_disconnect_reason = None

    def set_event_listener(self, listener):
        self.receiver = listener.on_message

    async def connect(self, channel):
        self.loop = asyncio.get_running_loop()
        self.closed = asyncio.Event()
        self.connected = True

    async def disconnect(self):
        self.connected = False

    async def wait_disconnected(self):
        await self.closed.wait()

    def push(self, text):
        self.receiver(ChatMessage(text, text, datetime.now(UTC), "youtube"))

    def end(self, fatal=False):
        self.normal_end = not fatal
        self.fatal_disconnect_reason = "fixture fatal" if fatal else None
        self.loop.call_soon_threadsafe(self.closed.set)


class Engine:
    def __init__(self, preparation=None):
        self.preparation = preparation
        self.calls = []

    def ensure_voice(self, voice):
        if self.preparation is not None:
            assert self.preparation.wait(3)

    def speak(self, text, voice, **opts):
        self.calls.append(text)
        return text.encode()


def controller(listener, engine, player, *, ttl=0, size=2):
    c = SimpleModeController(
        engines={"piper": engine}, listener_factory=lambda: listener,
        player=player, queue_size=size,
        filter_settings=FilterSettings(cooldown_seconds=0, max_message_age_s=ttl),
    )
    c._log = Mock()
    return c


def start(c, listener):
    c.start("abcdefghijk", DEFAULT_VOICE, platform="youtube")
    wait(lambda: listener.connected)


def test_age_clock_excludes_union_of_pause_and_preparation():
    tick = [0.0]
    c = AgeClock(lambda: tick[0])
    tick[0] = 2
    c.freeze("preparing")
    tick[0] = 3
    c.freeze("pause")
    c.freeze("pause")  # repeated clicks must not add another hold
    tick[0] = 8
    c.thaw("preparing")
    assert c.now() == 2
    tick[0] = 9
    c.thaw("pause")
    c.thaw("pause")
    tick[0] = 12
    assert c.now() == 5


def test_rc4_options_migrate_with_explicit_private_settings_winning(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text('{"theme":"mint","queue":{"size":400,"pause_s":6,"prepare_ahead":false},"stream_audio":{"depth":3,"future_setting":"preserve"}}')
    with patch("lindoma.core.stream_buffer.current", return_value=SimpleNamespace(settings_file=p)):
        options = StreamOptions.load()
        assert (options.size, options.gap_ms, options.depth) == (400,6000,3)
        options.save()
        assert StreamOptions.load() == options
        assert '"future_setting": "preserve"' in p.read_text()
        assert '"theme": "mint"' in p.read_text()
        p.write_text('{"stream_audio":{"size":0,"gap_ms":99999,"depth":99}}')
        assert StreamOptions.load() == StreamOptions(3,10000,True,True,True,100)


def test_skip_waiting_never_evicts_other_live_row_when_full():
    l, e = Listener(), Engine()
    entered, finish = threading.Event(), threading.Event()
    played = []

    def player(wav, _volume):
        played.append(wav.decode())
        if wav == b"Alpha":
            entered.set()
            assert finish.wait(3)

    c = controller(l, e, player)
    start(c,l)
    try:
        l.push("Alpha")
        assert entered.wait(1)
        l.push("Beta")
        l.push("Gamma")
        wait(lambda: len(c.pending_messages) == 3)
        assert c.skip_waiting(c.pending_messages[-1].message_id)
        l.push("Delta")
        wait(lambda: any(m.message == "Delta" for m in c.pending_messages))
        finish.set()
        wait(lambda: c.played == 3)
        assert played == ["Alpha", "Beta", "Delta"]
        assert c.drop_counts == {"skipped": 1}
    finally:
        finish.set()
        c.stop()


def test_standalone_handler_compacts_before_full_eviction():
    c = SimpleModeController(filter_settings=FilterSettings(cooldown_seconds=0))
    c._log = Mock()
    queue = asyncio.Queue(maxsize=2)
    receive = c._make_handler(queue)
    for text in ("Beta", "Gamma"):
        receive(SimpleNamespace(user=text, message=text))
    assert c.skip_waiting(c.pending_messages[-1].message_id)
    receive(SimpleNamespace(user="Delta", message="Delta"))
    assert [queue.get_nowait()[1] for _ in range(2)] == ["Beta", "Delta"]
    assert c.drop_counts == {"skipped": 1}


def test_paused_claim_counts_against_waiting_capacity():
    l, e = Listener(), Engine()
    played = []
    c = controller(l, e, lambda wav,v:played.append(wav), size=2)
    start(c,l)
    try:
        c.pause()
        l.push("one")
        wait(lambda: len(c.pending_messages) == 1 and c._queue.qsize() == 0)
        l.push("two")
        l.push("three")
        wait(lambda: any(m.message == "three" for m in c.pending_messages))
        assert [m.message for m in c.pending_messages] == ["two","three"]
        assert c.drop_counts == {"queue_full":1}
        c.resume()
        wait(lambda: c.played == 2)
        assert played == [b"two", b"three"]
    finally:
        c.stop()


def test_cold_preparation_and_pause_freeze_ttl_but_active_backlog_expires():
    l, ready = Listener(), threading.Event()
    played = []
    c = controller(l, Engine(ready), lambda wav,v:played.append(wav), ttl=.18, size=8)
    start(c,l)
    try:
        l.push("first")
        wait(lambda: len(c.pending_messages) == 1)
        c.pause()
        time.sleep(.25)  # > active TTL, with nested startup+pause holds
        ready.set()
        time.sleep(.25)  # startup finishes while user pause remains
        c.resume()
        wait(lambda: c.played == 1)
        assert played == [b"first"]
        assert c.drop_counts.get("stale",0) == 0
    finally:
        ready.set()
        c.stop()


def test_normal_eof_drains_already_accepted_full_queue():
    l, ready = Listener(), threading.Event()
    played = []
    c = controller(l, Engine(ready), lambda wav,v:played.append(wav))
    start(c,l)
    try:
        l.push("one")
        l.push("two")
        wait(lambda: len(c.pending_messages) == 2)
        l.end()
        wait(lambda: c._source_eof)
        assert c.running
        ready.set()
        assert c.wait(3) is None
        assert not c.running and played == [b"one", b"two"]
        assert c.drop_counts == {}
    finally:
        ready.set()
        c.stop()


@pytest.mark.parametrize(
    ("language", "expected"),
    [("ru", "Трансляция завершена"), ("en", "Stream ended")],
)
def test_normal_eof_preserves_terminal_status(language: str, expected: str) -> None:
    listener = Listener()
    ready = threading.Event()
    played: list[bytes] = []
    statuses: list[tuple[str, str]] = []
    c = controller(listener, Engine(ready), lambda wav, volume: played.append(wav))
    c.on_status = lambda text, kind: statuses.append((text, kind))

    def translate(ru: str, en: str) -> str:
        return en if language == "en" else ru

    c.translate_status = translate
    start(c, listener)
    try:
        listener.push("one")
        listener.push("two")
        wait(lambda: len(c.pending_messages) == 2)
        listener.end()
        wait(lambda: c._source_eof)
        assert not any(kind == "stopped" for _, kind in statuses)
        ready.set()
        assert c.wait(3) is None
        assert played == [b"one", b"two"]
        assert statuses[-1] == (expected, "stopped")
    finally:
        ready.set()
        c.stop()


def test_fatal_disconnect_cancels_pending_instead_of_draining():
    l, ready = Listener(), threading.Event()
    played = []
    c = controller(l, Engine(ready), lambda wav,v:played.append(wav))
    statuses: list[tuple[str, str]] = []
    c.on_status = lambda text, kind: statuses.append((text, kind))
    start(c,l)
    try:
        l.push("one")
        l.push("two")
        wait(lambda: len(c.pending_messages) == 2)
        l.end(fatal=True)
        assert c.wait(3) is not None
        assert not c.running and played == []
        assert not c.pending_messages
        assert c.drop_counts.get("session_error",0) == 2
        assert [text for text, kind in statuses if kind == "stopped"] == ["Остановлено"]
    finally:
        ready.set()
        c.stop()


def test_user_stop_while_eof_and_pause_does_not_drain():
    l, ready = Listener(), threading.Event()
    played = []
    c = controller(l, Engine(ready), lambda wav,v:played.append(wav))
    statuses: list[tuple[str, str]] = []
    c.on_status = lambda text, kind: statuses.append((text, kind))
    start(c,l)
    try:
        c.pause()
        l.push("one")
        wait(lambda: len(c.pending_messages) == 1)
        l.end()
        wait(lambda: c._source_eof)
        ready.set()
        c.stop(timeout=2)
        assert not c.running and played == []
        assert c.drop_counts.get("stopped",0) == 1
        assert [text for text, kind in statuses if kind == "stopped"] == ["Остановлено"]
    finally:
        ready.set()
        c.stop()


@pytest.mark.parametrize("target", [
    "abcdefghijk", "youtube.com/watch?v=abcdefghijk", "https://youtu.be/abcdefghijk",
    "https://www.youtube.com/live/abcdefghijk", "https://m.youtube.com/embed/abcdefghijk",
])
def test_youtube_id_local(target):
    assert youtube_video_id(target) == "abcdefghijk"


@pytest.mark.parametrize("target", [
    "bad", "https://example.com/watch?v=abcdefghijk", "https://youtube.com@evil.example/watch?v=abcdefghijk",
    "https://youtube.com/watch?v=abcdefghijk&v=12345678901", "https://youtu.be/abcdefghijk/one",
    "https://youtube.com/watch?v=abcdefghijk&v=",
])
def test_youtube_bad_target(target):
    with pytest.raises(ValueError):
        youtube_video_id(target)


def test_youtube_final_batch_kept_and_orderly_end_distinct():
    item = SimpleNamespace(id="fixture", author=SimpleNamespace(name="viewer"), message="last")
    c = YouTubeListener()
    chat = Mock()
    chat.is_alive.side_effect = [True, False]
    chat.get.return_value = SimpleNamespace(items=[item])
    c._chat = chat
    result = []
    c.set_event_listener(ChatEventListener(on_message=lambda msg: result.append(msg.message)))
    c._pump()
    assert result == ["last"] and c.normal_end and c.fatal_disconnect_reason is None


def test_youtube_only_explicit_end_after_good_poll_is_graceful():
    from pytchat.exceptions import ChatDataFinished, FailedExtractContinuation
    for exc, expect_end in ((ChatDataFinished(), True),(FailedExtractContinuation(),False)):
        c = YouTubeListener()
        c._had_poll = True
        chat = Mock()
        chat.is_alive.return_value = True
        chat.get.side_effect = exc
        c._chat = chat
        c._pump()
        assert c.normal_end is expect_end
        assert bool(c.fatal_disconnect_reason) is not expect_end


def test_prefetch_byte_budget_does_not_remove_waiting_message():
    owner = Mock()
    owner._voice_id, owner._speed_revision, owner._model_revision = "voice", 0, 0
    owner._has_pending.return_value = True
    buf = SpeechBuffer(owner)
    buf.ready[("a", *buf.signature())] = ((b"x" * (33 * 1024**2), False), 0, 0)
    buf.prune()
    assert not buf.ready and owner.ready_count == 0


@pytest.mark.asyncio
async def test_health_sampler_primes_and_reuses_one_process(monkeypatch):
    process = Mock()
    process.memory_info.return_value = SimpleNamespace(rss=2 * 1024**2)
    process.cpu_percent.side_effect = [0.0, 12.0, 24.0]
    constructor = Mock(return_value=process)
    monkeypatch.setattr("psutil.Process", constructor)
    c = SimpleModeController()
    c._log = Mock()
    ticks = iter([TimeoutError(),TimeoutError(),None])
    async def interval(awaitable, timeout):
        awaitable.close()
        tick = next(ticks)
        if tick is not None:
            raise tick
    with patch("lindoma.core.runtime.asyncio.wait_for", side_effect=interval):
        await c._health_loop(asyncio.Queue(), asyncio.Event())
    assert constructor.call_count == 1 and process.cpu_percent.call_count == 3
    values = [call.kwargs["cpu_percent"] for call in c._log.system_health.call_args_list]
    assert values == [12,24]


def test_diagnostics_no_memory_stage_and_session_error_safe():
    assert _safe_event({"event":"silero_failure","stage":"no_memory","secret":"not exported"}) == {
        "event":"silero_failure","stage":"no_memory"}
    assert _safe_event({"event":"message_dropped","reason":"session_error"}) == {
        "event":"message_dropped","reason":"session_error"}
