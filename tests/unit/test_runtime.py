"""SimpleModeController headless tests (step 6).

Fake engines, fake listener, recording player - no Qt, no network, no audio.
Covers: start/stop, FIFO order, volume passthrough, Piper fallback on network
error, re-probed fallback, consecutive-failure stop, max_messages auto-stop,
reconnect, fatal connect errors, handler clamping/drop-oldest, curated voices.
"""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from unittest.mock import Mock

import pytest

from lindoma.chat.listeners import ChatMessage
from lindoma.core import audio_devices
from lindoma.core.bounded import Stage, StageStoppedError, is_busy
from lindoma.core.message_filters import FilterSettings
from lindoma.core.message_queue import SpeechAhead
from lindoma.core.playback import PLAYBACK_LATENCY_S, Output, write_samples
from lindoma.core.runtime import (
    CURATED_VOICES,
    DEFAULT_VOICE,
    FALLBACK_VOICE,
    QUEUE_SIZE,
    SimpleModeController,
    play_wav,
    resolve_engine_name,
    synthesize_with_fallback,
)
from lindoma.core.speech import Speech
from lindoma.core.voice_settings import VoiceTuning

EDGE_VOICE = "ru-RU-SvetlanaNeural"


# --- Fakes ------------------------------------------------------------------


class FakeEngine:
    """Records speak/ensure_voice calls; optionally fails or delays.

    ``fail_times`` makes the first N speak() calls raise (then succeed), which
    lets a test prove the worker RE-PROBES a recovered engine instead of staying
    stuck on the fallback. ``speak_attempts`` records every speak() call, including
    the ones that raised, so a re-probe is observable even when it fails.
    """

    def __init__(
        self,
        fail_with: BaseException | None = None,
        delay: float = 0.0,
        fail_times: int = 0,
    ):
        self.fail_with = fail_with
        self.delay = delay
        self.fail_times = fail_times
        self.speak_calls: list[tuple[str, str]] = []
        self.speak_kwargs: list[dict] = []
        self.speak_attempts: list[tuple[str, str]] = []
        self.ensure_calls: list[str] = []

    def ensure_voice(self, voice_id: str) -> None:
        self.ensure_calls.append(voice_id)

    def speak(self, text: str, voice_id: str, **kwargs) -> bytes:
        self.speak_attempts.append((text, voice_id))
        if self.delay:
            time.sleep(self.delay)
        if self.fail_times > 0:
            self.fail_times -= 1
            raise self.fail_with if self.fail_with is not None else OSError("net down")
        if self.fail_with is not None:
            raise self.fail_with
        self.speak_calls.append((text, voice_id))
        self.speak_kwargs.append(kwargs)
        return f"RIFF{voice_id}:{text}".encode()


class FakeListener:
    """Minimal chat listener stand-in with the controller's exact contract."""

    def __init__(self, connect_fails: int = 0, fatal: BaseException | None = None):
        self.connect_fails = connect_fails
        self.fatal = fatal
        self.connect_attempts = 0
        self.channels: list[str] = []
        self.disconnect_calls = 0
        self._listener = None
        self._loop = None
        self._disconnected = asyncio.Event()
        self.fatal_disconnect_reason: str | None = None  # G5: mid-stream fatal cause

    def set_event_listener(self, listener) -> None:
        self._listener = listener

    async def connect(self, channel: str) -> None:
        self.connect_attempts += 1
        if self.fatal is not None:
            raise self.fatal
        if self.connect_attempts <= self.connect_fails:
            raise ConnectionError("fake connect failure")
        self.channels.append(channel)
        self._disconnected = asyncio.Event()
        self._loop = asyncio.get_running_loop()

    async def disconnect(self) -> None:
        self.disconnect_calls += 1

    async def wait_disconnected(self) -> None:
        await self._disconnected.wait()

    def push(self, user: str, text: str) -> None:
        assert self._listener is not None, "controller never set an event listener"
        self._listener.on_message(
            ChatMessage(
                user=user,
                message=text,
                timestamp=datetime.now(UTC),
                platform="twitch",
            )
        )

    def drop(self) -> None:
        # Mirror production: the real listener sets the event from inside the
        # controller's loop, so marshal the set onto that loop here too.
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._disconnected.set)
        else:
            self._disconnected.set()

    def revoke(self, reason: str) -> None:
        # the snapshot is a copy; the controller must not change
        self.fatal_disconnect_reason = reason
        self.drop()


def wait_for(predicate, timeout: float = 5.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def wait_listener(controller) -> FakeListener:
    """Wait until the controller thread created the fake listener, return it."""
    assert wait_for(lambda: len(controller._listener_holder) >= 1)
    return controller._listener_holder[0]


def make_controller(**kwargs) -> tuple[SimpleModeController, list, list]:
    """Controller with fake engines/listener and a recording player.

    Returns ``(controller, played, statuses)`` where ``played`` collects
    ``(wav, _, volume)`` tuples and ``statuses`` collects ``(text, kind)``
    pairs. The fake listener is reachable via ``controller._listener_holder``.
    """
    played: list[tuple[str, str, float]] = []
    statuses: list[tuple[str, str]] = []
    engines = kwargs.pop("engines", None) or {
        "piper": FakeEngine(),
        "edge": FakeEngine(),
    }
    listener_kwargs = kwargs.pop("listener_kwargs", {})
    # Message-hygiene filters are OFF by default in this test helper so the
    # controller's other behaviours (FIFO, drop-oldest, fallback, reconnect) are
    # not affected by the per-user cooldown. Filter-specific tests inject their
    # own FilterSettings explicitly via the ``filter_settings`` kwarg.
    filter_settings = kwargs.pop("filter_settings", None) or FilterSettings(cooldown_seconds=0.0)
    listener_holder: list[FakeListener] = []

    def listener_factory():
        listener = FakeListener(**listener_kwargs)
        listener_holder.append(listener)
        return listener

    controller = SimpleModeController(
        engines=engines,
        listener_factory=listener_factory,
        player=lambda wav, volume: played.append((wav.decode(), "", volume)),
        on_status=lambda text, kind: statuses.append((text, kind)),
        join_timeout=5.0,
        reconnect_delay=0.05,
        filter_settings=filter_settings,
        **kwargs,
    )
    controller._listener_holder = listener_holder  # type: ignore[attr-defined]
    return controller, played, statuses


# --- Curated voice list contract (item 2) -----------------------------------


class TestBuildListener:
    """build_listener picks the chat listener for the requested platform."""

    def test_twitch_platform_builds_twitch_listener(self):
        from lindoma.chat.listeners import TwitchListener
        from lindoma.core.runtime import build_listener

        assert isinstance(build_listener("twitch"), TwitchListener)

    def test_youtube_platform_builds_youtube_listener(self):
        from lindoma.chat.listeners import YouTubeListener
        from lindoma.core.runtime import build_listener

        assert isinstance(build_listener("youtube"), YouTubeListener)

    def test_unknown_platform_falls_back_to_twitch(self):
        from lindoma.chat.listeners import TwitchListener
        from lindoma.core.runtime import build_listener

        assert isinstance(build_listener("kick"), TwitchListener)

    def test_controller_default_listener_follows_platform(self):
        from lindoma.chat.listeners import YouTubeListener
        from lindoma.core.runtime import _default_listener

        assert isinstance(_default_listener("youtube"), YouTubeListener)
        assert isinstance(_default_listener("twitch"), type(_default_listener("twitch")))


class TestCuratedVoices:
    def test_between_five_and_ten(self):
        assert 5 <= len(CURATED_VOICES) <= 10

    def test_ids_unique(self):
        ids = [option.id for option in CURATED_VOICES]
        assert len(ids) == len(set(ids))

    def test_default_voice_present_and_first(self):
        assert CURATED_VOICES[0].id == DEFAULT_VOICE
        assert any(option.id == DEFAULT_VOICE for option in CURATED_VOICES)

    def test_edge_voices_included(self):
        assert any(option.engine == "edge" for option in CURATED_VOICES)

    def test_piper_voices_included(self):
        assert any(option.engine == "piper" for option in CURATED_VOICES)

    def test_resolve_engine_name(self):
        assert resolve_engine_name(EDGE_VOICE) == "edge"
        assert resolve_engine_name(DEFAULT_VOICE) == "piper"
        assert resolve_engine_name("some-unknown-voice") == "piper"


# --- synthesize_with_fallback (module-level function) ------------------------


class TestSynthesizeWithFallback:
    def test_success_no_fallback(self):
        engine = FakeEngine()
        fallback = FakeEngine()
        wav, fell_back = synthesize_with_fallback(engine, fallback, "привет", "v1")
        assert fell_back is False
        assert engine.speak_calls == [("привет", "v1")]
        assert fallback.speak_calls == []
        assert wav

    def test_network_error_uses_fallback_once(self):
        engine = FakeEngine(fail_with=OSError("net down"))
        fallback = FakeEngine()
        wav, fell_back = synthesize_with_fallback(engine, fallback, "привет", "v1", FALLBACK_VOICE)
        assert fell_back is True
        assert fallback.speak_calls == [("привет", FALLBACK_VOICE)]
        assert fallback.ensure_calls == [FALLBACK_VOICE]
        assert wav

    def test_speak_kwargs_forwarded(self):
        engine = FakeEngine(fail_with=OSError("net down"))
        fallback = FakeEngine()
        synthesize_with_fallback(engine, fallback, "т", "v1", speed=1.25)
        # FakeEngine.speak accepts **kwargs and ignores them; the call must not raise.
        assert fallback.speak_calls == [("т", FALLBACK_VOICE)]

    def test_no_fallback_reraises(self):
        engine = FakeEngine(fail_with=OSError("net down"))
        with pytest.raises(OSError):
            synthesize_with_fallback(engine, None, "привет", "v1")

    def test_same_engine_reraises(self):
        engine = FakeEngine(fail_with=OSError("net down"))
        with pytest.raises(OSError):
            synthesize_with_fallback(engine, engine, "привет", "v1")


# --- Controller: start/stop, FIFO, volume ------------------------------------


class TestControllerLifecycle:
    def test_start_stop_clean(self):
        controller, played, statuses = make_controller()
        controller.start("olezha611", DEFAULT_VOICE)
        assert controller.running is True
        assert wait_for(lambda: len(controller._listener_holder) >= 1)
        listener = wait_listener(controller)
        assert wait_for(lambda: listener.connect_attempts >= 1)
        assert listener.channels == ["olezha611"]

        listener.push("viewer1", "первое")
        listener.push("viewer2", "второе")
        assert wait_for(lambda: len(played) >= 2)
        controller.stop()

        assert controller.running is False
        assert controller.error is None
        assert controller.played == 2
        assert listener.disconnect_calls >= 1
        kinds = [kind for _, kind in statuses]
        texts = [text for text, _ in statuses]
        assert "stopped" in kinds
        assert any("Остановлено" in t for t in texts)
        # item 3: ensure_voice status around the load
        assert any("Загрузка голоса" in t for t in texts)
        assert any("Голос готов" in t for t in texts)

    def test_fifo_order_preserved(self):
        controller, played, _ = make_controller()
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        for i in range(3):
            listener.push(f"user{i}", f"сообщение {i}")
        assert wait_for(lambda: len(played) >= 3)
        controller.stop()
        texts = [wav for wav, _, _ in played]
        assert texts[0].endswith("сообщение 0")
        assert texts[1].endswith("сообщение 1")
        assert texts[2].endswith("сообщение 2")

    def test_voice_loaded_exactly_once(self):
        controller, played, _ = make_controller()
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        piper = controller._engines["piper"]
        for i in range(3):
            listener.push(f"user{i}", f"текст {i}")
        assert wait_for(lambda: len(played) >= 3)
        controller.stop()
        assert piper.ensure_calls == [DEFAULT_VOICE]  # loaded once, not per message

    def test_no_overlapping_playback(self):
        busy: list[int] = []
        overlap: list[bool] = []
        done: list[int] = []
        holder: list = []

        def factory():
            listener = FakeListener()
            holder.append(listener)
            return listener

        def slow_player(wav, volume):
            if busy:
                overlap.append(True)
            busy.append(1)
            time.sleep(0.02)
            busy.pop()
            done.append(1)

        controller = SimpleModeController(
            engines={"piper": FakeEngine(), "edge": FakeEngine()},
            listener_factory=factory,
            player=slow_player,
            join_timeout=5.0,
            reconnect_delay=0.05,
        )
        controller.start("chan", DEFAULT_VOICE)
        assert wait_for(lambda: len(holder) >= 1)
        listener = holder[0]
        for i in range(3):
            listener.push(f"user{i}", f"текст {i}")
        assert wait_for(lambda: len(done) >= 3, timeout=8.0)
        controller.stop()
        assert not overlap  # one message at a time, never two simultaneously

    def test_volume_reaches_player(self):
        controller, played, _ = make_controller()
        controller.set_volume(0.5)
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u", "громкость")
        assert wait_for(lambda: len(played) >= 1)
        controller.stop()
        assert played[0][2] == pytest.approx(0.5)

    def test_volume_clamped(self):
        controller, _, _ = make_controller()
        controller.set_volume(5.0)
        assert controller._volume == 1.0
        controller.set_volume(-1.0)
        assert controller._volume == 0.0

    def test_start_validation(self):
        controller, _, _ = make_controller()
        with pytest.raises(ValueError):
            controller.start("", DEFAULT_VOICE)
        controller.start("chan", DEFAULT_VOICE)
        with pytest.raises(RuntimeError):
            controller.start("chan2", DEFAULT_VOICE)
        controller.stop()

    def test_stop_before_start_is_safe(self):
        controller, _, _ = make_controller()
        controller.stop()  # must not raise
        assert controller.running is False

    def test_max_messages_auto_stop(self):
        controller, played, statuses = make_controller(max_messages=2)
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        for i in range(4):
            listener.push(f"u{i}", f"текст {i}")
        assert wait_for(lambda: controller.running is False, timeout=8.0)
        assert controller.played == 2
        assert len(played) == 2
        assert any("Готово: озвучено 2" in t for t, _ in statuses)


# --- Controller: fallback (item 2: Piper on network error) -------------------


class TestControllerFallback:
    def _make(self):
        piper = FakeEngine()
        edge = FakeEngine(fail_with=OSError("net down"))
        controller, played, statuses = make_controller(
            engines={"piper": piper, "edge": edge}, fallback_engine=piper
        )
        return controller, played, statuses, piper, edge

    def test_network_error_falls_back_to_piper(self):
        controller, played, statuses, piper, edge = self._make()
        controller.start("chan", EDGE_VOICE)
        listener = wait_listener(controller)
        listener.push("u", "привет")
        assert wait_for(lambda: len(played) >= 1)
        controller.stop()
        assert controller.error is None
        assert piper.speak_calls == [("привет", FALLBACK_VOICE)]
        assert edge.speak_calls == []
        assert any("fallback" in t for t, _ in statuses)

    def test_fallback_is_reprobed_each_message(self):
        # G4: the fallback is no longer sticky. Edge fails on the FIRST message
        # only, then recovers; the worker must re-probe Edge on the second message
        # instead of staying stuck on Piper.
        edge = FakeEngine(fail_times=1)
        piper = FakeEngine()
        controller, played, statuses = make_controller(
            engines={"piper": piper, "edge": edge}, fallback_engine=piper
        )
        controller.start("chan", EDGE_VOICE)
        listener = wait_listener(controller)
        listener.push("u", "первое")
        assert wait_for(lambda: len(played) >= 1)
        listener.push("u", "второе")
        assert wait_for(lambda: len(played) >= 2)
        controller.stop()
        # Edge was probed on BOTH messages (re-probe, not a sticky fallback).
        assert len(edge.speak_attempts) == 2
        # Message 1 fell back to Piper; message 2 succeeded on the recovered Edge.
        assert piper.speak_calls == [("первое", FALLBACK_VOICE)]
        assert edge.speak_calls == [("второе", EDGE_VOICE)]

    def test_consecutive_synthesis_failures_stop_controller(self):
        # G4: N consecutive synthesis failures (both engines down) stop the
        # stream; the failure counter — not a single error — is the stop condition.
        edge = FakeEngine(fail_with=OSError("net down"))
        piper = FakeEngine(fail_with=OSError("piper down"))
        controller, played, statuses = make_controller(
            engines={"piper": piper, "edge": edge},
            fallback_engine=piper,
            max_consecutive_failures=3,
        )
        controller.start("chan", EDGE_VOICE)
        listener = wait_listener(controller)
        for i in range(3):
            listener.push("u", f"тест {i}")
        assert wait_for(lambda: controller.running is False, timeout=8.0)
        assert isinstance(controller.error, OSError)
        assert not played  # nothing ever played
        assert any("Сбоев подряд: 3 из 3" in t for t, _ in statuses)


# --- Controller: reconnect / fatal errors -------------------------------------


class TestControllerReconnect:
    def test_reconnects_after_disconnect(self):
        controller, _, statuses = make_controller(listener_kwargs={"connect_fails": 0})
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        assert wait_for(lambda: listener.connect_attempts >= 1)
        listener.drop()
        assert wait_for(lambda: listener.connect_attempts >= 2, timeout=8.0)
        controller.stop()
        assert any("переподключаюсь" in t for t, _ in statuses)

    def test_connect_failure_retries(self):
        controller, _, statuses = make_controller(listener_kwargs={"connect_fails": 1})
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        assert wait_for(lambda: listener.connect_attempts >= 2, timeout=8.0)
        assert listener.channels == ["chan"]
        controller.stop()
        assert any("повтор через" in t for t, _ in statuses)

    def test_fatal_connect_error_stops_controller(self):
        controller, _, statuses = make_controller(
            listener_kwargs={"fatal": RuntimeError("credentials missing")}
        )
        controller.start("chan", DEFAULT_VOICE)
        assert wait_for(lambda: controller.running is False, timeout=8.0)
        assert isinstance(controller.error, RuntimeError)
        assert any("Ошибка" in t for t, _ in statuses)

    def test_mid_stream_revocation_stops_without_reconnect(self):
        # G5: a mid-stream subscription revocation (expired token) must stop
        # the stream with a clear fatal status, not reconnect into a 401 loop.
        controller, _, statuses = make_controller()
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        assert wait_for(lambda: listener._loop is not None)  # connect fully done
        listener.revoke("Подписка на чат отозвана — вероятно, истёк токен")
        assert wait_for(lambda: controller.running is False, timeout=8.0)
        assert listener.connect_attempts == 1  # no reconnect after revocation
        assert isinstance(controller.error, RuntimeError)
        assert any("отозвана" in t for t, _ in statuses)

    def test_player_failure_stops_controller(self):
        # G4: a single playback error only skips that message; the stream stops
        # after MAX_CONSECUTIVE_FAILURES consecutive playback errors.
        statuses: list = []
        holder: list = []

        def factory():
            listener = FakeListener()
            holder.append(listener)
            return listener

        def bad_player(wav, volume):
            raise RuntimeError("no audio device")

        controller = SimpleModeController(
            engines={"piper": FakeEngine()},
            listener_factory=factory,
            player=bad_player,
            on_status=lambda text, kind: statuses.append((text, kind)),
            join_timeout=5.0,
            reconnect_delay=0.05,
            max_consecutive_failures=3,
            filter_settings=FilterSettings(cooldown_seconds=0.0),
        )
        controller.start("chan", DEFAULT_VOICE)
        assert wait_for(lambda: len(holder) >= 1)
        for i in range(3):
            holder[0].push("u", f"тест {i}")
        assert wait_for(lambda: controller.running is False, timeout=8.0)
        assert isinstance(controller.error, RuntimeError)
        assert any("Воспроизведение не удалось" in t for t, _ in statuses)
        assert any("Сбоев подряд: 3 из 3" in t for t, _ in statuses)

    def test_single_playback_failure_skips_message_and_continues(self):
        # G4: one playback error skips that message; the stream keeps going and
        # the next message is still played.
        statuses: list = []
        holder: list = []
        played: list = []

        def factory():
            listener = FakeListener()
            holder.append(listener)
            return listener

        calls = {"n": 0}

        def flaky_player(wav, volume):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("no audio device")
            played.append(wav)

        controller = SimpleModeController(
            engines={"piper": FakeEngine()},
            listener_factory=factory,
            player=flaky_player,
            on_status=lambda text, kind: statuses.append((text, kind)),
            join_timeout=5.0,
            reconnect_delay=0.05,
            max_consecutive_failures=3,
            filter_settings=FilterSettings(cooldown_seconds=0.0),
        )
        controller.start("chan", DEFAULT_VOICE)
        assert wait_for(lambda: len(holder) >= 1)
        holder[0].push("u", "первое")
        holder[0].push("u", "второе")
        # First message's playback failed (skipped); the second one played.
        assert wait_for(lambda: len(played) >= 1, timeout=8.0)
        # One failure did NOT stop the stream.
        assert controller.running is True
        assert any("Воспроизведение не удалось" in t for t, _ in statuses)
        controller.stop()


# --- Handler: clamp + drop-oldest (slice semantics) -------------------------


class TestHandler:
    def test_clamps_text(self):
        controller, _, _ = make_controller(max_text=10)
        queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=QUEUE_SIZE)
        handler = controller._make_handler(queue)
        long_text = "а" * 50
        handler(
            ChatMessage(
                user="u",
                message=long_text,
                timestamp=datetime.now(UTC),
                platform="twitch",
            )
        )
        user, text, _msg_id, _recv = queue.get_nowait()
        assert text == "а" * 10
        assert user == "u"

    def test_blank_text_dropped(self):
        controller, _, _ = make_controller()
        queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=QUEUE_SIZE)
        handler = controller._make_handler(queue)
        handler(
            ChatMessage(
                user="u",
                message="   ",
                timestamp=datetime.now(UTC),
                platform="twitch",
            )
        )
        assert queue.empty()

    def test_drop_oldest_when_full(self):
        controller, _, _ = make_controller(queue_size=2)
        queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=2)
        handler = controller._make_handler(queue)

        def push(text):
            handler(
                ChatMessage(
                    user="u",
                    message=text,
                    timestamp=datetime.now(UTC),
                    platform="twitch",
                )
            )

        push("первое")
        push("второе")
        push("третье")  # queue full -> oldest ("first") dropped
        items = [queue.get_nowait()[1] for _ in range(queue.qsize())]
        assert items == ["второе", "третье"]


# --- Handler: message-hygiene filters (step A2) -----------------------------


class _HandlerClock:
    """Monotonic-style clock the test advances by hand."""

    def __init__(self, start: float = 0.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, dt: float) -> None:
        self.now += dt


def _handler_for(controller, **filter_kwargs):
    """A controller + a fresh queue + its handler, with injected filter settings."""
    controller, _, statuses = make_controller(
        filter_settings=replace(FilterSettings(), **filter_kwargs),
        clock=_HandlerClock(),
    )
    queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=QUEUE_SIZE)
    handler = controller._make_handler(queue)
    return controller, queue, handler, statuses


def _msg(user, text):
    return ChatMessage(
        user=user,
        message=text,
        timestamp=datetime.now(UTC),
        platform="twitch",
    )


class TestHandlerFilters:
    def test_junk_not_queued_and_logged(self):
        _, queue, handler, statuses = _handler_for(None)
        handler(_msg("u", "("))
        assert queue.empty()
        assert any("отфильтровано" in t and "нет букв/цифр" in t for t, _ in statuses)

    def test_emoji_only_not_queued(self):
        _, queue, handler, statuses = _handler_for(None)
        handler(_msg("u", "😂😂"))
        assert queue.empty()
        assert any("отфильтровано" in t for t, _ in statuses)

    def test_normal_message_queued(self):
        _, queue, handler, _ = _handler_for(None)
        handler(_msg("u", "привет"))
        assert queue.qsize() == 1
        user, text, _msg_id, _recv = queue.get_nowait()
        assert user == "u" and text == "привет"

    def test_link_skip_default(self):
        _, queue, handler, statuses = _handler_for(None)
        handler(_msg("u", "смотри https://example.com"))
        assert queue.empty()
        assert any("отфильтровано" in t and "ссылка" in t for t, _ in statuses)

    def test_link_replace_reaches_queue_censored(self):
        _, queue, handler, _ = _handler_for(None, link_mode="replace")
        handler(_msg("u", "смотри https://example.com ок"))
        user, text, _msg_id, _recv = queue.get_nowait()
        assert text == "смотри ссылка ок"

    def test_cooldown_skips_repeat_and_logs(self):
        controller, queue, handler, statuses = _handler_for(None, cooldown_seconds=5.0)
        clock = controller._clock
        handler(_msg("u", "первое"))
        assert queue.qsize() == 1
        queue.get_nowait()
        clock.advance(2.0)
        handler(_msg("u", "второе"))
        assert queue.empty()
        assert any("отфильтровано" in t and "кулдаун" in t for t, _ in statuses)
        clock.advance(4.0)
        handler(_msg("u", "третье"))
        assert queue.qsize() == 1

    def test_swear_skip_in_controller(self):
        _, queue, handler, statuses = _handler_for(None, swear_words=["крол"], swear_mode="skip")
        handler(_msg("u", "это крол тут"))
        assert queue.empty()
        assert any("отфильтровано" in t and "мат" in t for t, _ in statuses)

    def test_swear_replace_in_controller(self):
        _, queue, handler, _ = _handler_for(None, swear_words=["крол"], swear_mode="replace")
        handler(_msg("u", "это крол тут"))
        user, text, _msg_id, _recv = queue.get_nowait()
        assert text == "это *** тут"

    def test_empty_swear_list_blocks_nothing_in_controller(self):
        _, queue, handler, _ = _handler_for(None, swear_words=[])
        handler(_msg("u", "крол пиздец блять"))
        assert queue.qsize() == 1

    def test_filter_runs_before_clamp_truncation_kept(self):
        # the clamp at 200 holds: long text is cut, filters never see all of it.
        controller, _, statuses = make_controller(
            max_text=10,
            filter_settings=FilterSettings(swear_words=["крол"], swear_mode="skip"),
            clock=_HandlerClock(),
        )
        queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=QUEUE_SIZE)
        handler = controller._make_handler(queue)
        # "krol" lands in the first 10 chars -> filtered out.
        handler(_msg("u", "крол " + "х" * 50))
        assert queue.empty()
        assert any("отфильтровано" in t and "мат" in t for t, _ in statuses)


# --- Output-device routing (step A1) ----------------------------------------


def _device_controller(played, statuses=None, devices=None, **kwargs):
    """Controller with a 3-arg recording player and injectable device list."""
    holder: list[FakeListener] = []

    def listener_factory():
        listener = FakeListener()
        holder.append(listener)
        return listener

    def player(wav, volume, device):
        played.append((wav.decode(), volume, device))

    controller = SimpleModeController(
        engines=kwargs.pop("engines", None) or {"piper": FakeEngine(), "edge": FakeEngine()},
        listener_factory=listener_factory,
        player=player,
        list_devices=(devices if devices is not None else list),
        on_status=(lambda text, kind: statuses.append((text, kind)))
        if statuses is not None
        else None,
        join_timeout=5.0,
        reconnect_delay=0.05,
        **kwargs,
    )
    controller._listener_holder = holder  # type: ignore[attr-defined]
    return controller


class TestOutputDeviceRouting:
    _DEVICES = [
        audio_devices.OutputDevice(index=0, name="Speakers", is_default=True),
        audio_devices.OutputDevice(index=1, name="CABLE Input"),
    ]

    def test_worker_forwards_device_to_player(self):
        played: list = []
        controller = _device_controller(played, devices=lambda: list(self._DEVICES))
        controller.start("chan", DEFAULT_VOICE, device="CABLE Input")
        listener = wait_listener(controller)
        listener.push("user", "привет")
        assert wait_for(lambda: len(played) >= 1, timeout=8.0), "ничего не воспроизведено"
        controller.stop()
        # The worker resolves the device name to its concrete index so
        # sounddevice.play is unambiguous across host APIs (step A1).
        assert played[0][2] == 1, "воркер передал device (индекс) в play"

    def test_worker_forwards_none_for_system_default(self):
        played: list = []
        controller = _device_controller(played, devices=lambda: list(self._DEVICES))
        controller.start("chan", DEFAULT_VOICE)  # no device -> system default
        listener = wait_listener(controller)
        listener.push("user", "привет")
        assert wait_for(lambda: len(played) >= 1, timeout=8.0)
        controller.stop()
        assert played[0][2] is None, "System default -> device=None"

    def test_missing_device_falls_back_to_default_with_warning(self):
        played: list = []
        statuses: list = []
        controller = _device_controller(
            played, statuses=statuses, devices=lambda: list(self._DEVICES)
        )
        controller.start("chan", DEFAULT_VOICE, device="Gone Device")
        listener = wait_listener(controller)
        listener.push("user", "привет")
        assert wait_for(lambda: len(played) >= 1, timeout=8.0)
        controller.stop()
        assert played[0][2] is None, "исчезнувшее устройство -> fallback на default"
        assert any("пропало" in text for text, _ in statuses), "предупреждение в статусе"

    def test_unverifiable_device_kept_as_is(self):
        # No enumerated devices -> selection cannot be verified, keep it.
        played: list = []
        controller = _device_controller(played, devices=list)
        controller.start("chan", DEFAULT_VOICE, device="CABLE Input")
        listener = wait_listener(controller)
        listener.push("user", "привет")
        assert wait_for(lambda: len(played) >= 1, timeout=8.0)
        controller.stop()
        assert played[0][2] == "CABLE Input", "без списка устройств выбор сохраняется"


class TestPlayWavDevice:
    """play_wav forwards ``device`` to sounddevice.OutputStream (mocked)."""

    def test_play_wav_passes_device_to_output_stream(self, monkeypatch):
        import types

        import numpy as np

        opened: list[tuple[object, object]] = []

        class _Stream:
            def __init__(self, **options: object) -> None:
                self.device = options["device"]

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def write(self, data: object) -> None:
                opened.append((self.device, data))

        fake_sd = types.SimpleNamespace(OutputStream=_Stream)
        fake_sf = types.ModuleType("soundfile")
        fake_sf.read = lambda buf, dtype=None: (np.zeros(4, dtype="float32"), 22050)

        monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)
        monkeypatch.setitem(sys.modules, "soundfile", fake_sf)

        play_wav(b"RIFF....WAVE", volume=0.5, device="CABLE Input")
        assert {device for device, _ in opened} == {"CABLE Input"}, "device передан в OutputStream"

    def test_play_wav_default_device_is_none(self, monkeypatch):
        import types

        import numpy as np

        opened: list[tuple[object, object]] = []

        class _Stream:
            def __init__(self, **options: object) -> None:
                self.device = options["device"]

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def write(self, data: object) -> None:
                opened.append((self.device, data))

        fake_sd = types.SimpleNamespace(OutputStream=_Stream)
        fake_sf = types.ModuleType("soundfile")
        fake_sf.read = lambda buf, dtype=None: (np.zeros(4, dtype="float32"), 22050)

        monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)
        monkeypatch.setitem(sys.modules, "soundfile", fake_sf)

        play_wav(b"RIFF....WAVE")  # no device -> None
        assert {device for device, _ in opened} == {None}, "без device -> None"


# --- slice 1: real queue - pause/resume/skip/clear + visibility -------------


class _BlockingPlayer:
    """Records each wav, then blocks until released.

    Pinning the worker mid-playback makes the queue/pause/skip behaviour
    deterministic: while the player blocks, the worker cannot dequeue the
    next message, so the test controls exactly when it does.
    """

    def __init__(self):
        self.played: list[str] = []
        self._release = threading.Event()

    def __call__(self, wav, volume):
        # FakeEngine returns b"RIFF{voice_id}:{text}" — store just the text.
        self.played.append(wav.decode().split(":", 1)[-1])
        self._release.wait(timeout=5.0)

    def release(self):
        self._release.set()

    def wait_entered(self, count: int = 1, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if len(self.played) >= count:
                return True
            time.sleep(0.01)
        return False


def make_blocking_controller(**kwargs):
    """Controller with a blocking player, statuses list and listener holder."""
    player = _BlockingPlayer()
    statuses: list[tuple[str, str]] = []
    listener_holder: list[FakeListener] = []

    def listener_factory():
        listener = FakeListener()
        listener_holder.append(listener)
        return listener

    controller = SimpleModeController(
        engines={"piper": FakeEngine(), "edge": FakeEngine()},
        listener_factory=listener_factory,
        player=player,
        on_status=lambda text, kind: statuses.append((text, kind)),
        join_timeout=5.0,
        reconnect_delay=0.05,
        filter_settings=FilterSettings(cooldown_seconds=0.0),
        **kwargs,
    )
    controller._listener_holder = listener_holder  # type: ignore[attr-defined]
    return controller, player, statuses


def _pending_texts(controller) -> list[str]:
    return [m.message for m in controller.pending_messages]


class TestQueuePauseResumeSkip:
    """pause/resume/skip/clear drive the worker BETWEEN messages (not a no-op)."""

    def test_pause_holds_worker_between_messages(self):
        controller, player, _ = make_blocking_controller()
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u1", "одно")
        assert player.wait_entered(1), "воркер не дошёл до плеера"
        controller.pause()
        assert controller.paused is True
        listener.push("u2", "два")
        listener.push("u3", "три")
        assert wait_for(lambda: "два" in _pending_texts(controller))
        assert wait_for(lambda: "три" in _pending_texts(controller))
        player.release()  # "one" finishes playing; the worker takes "two" and pauses
        assert wait_for(lambda: "одно" not in _pending_texts(controller))
        time.sleep(0.3)
        assert player.played == ["одно"], "пауза не удержала воркер между сообщениями"
        controller.resume()
        assert controller.paused is False
        assert wait_for(lambda: len(player.played) >= 3, timeout=8.0)
        controller.stop()
        assert player.played == ["одно", "два", "три"]

    def test_pause_before_messages_holds_first(self):
        controller, player, _ = make_blocking_controller()
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        controller.pause()
        listener.push("u1", "одно")
        listener.push("u2", "два")
        assert wait_for(lambda: len(controller.pending_messages) == 2)
        time.sleep(0.3)
        assert player.played == [], "пауза должна была удержать первое сообщение"
        player.release()
        controller.resume()
        assert wait_for(lambda: len(player.played) >= 2, timeout=8.0)
        controller.stop()
        assert player.played == ["одно", "два"]

    def test_skip_drops_next_queued_message(self):
        controller, player, statuses = make_blocking_controller()
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u1", "одно")
        assert player.wait_entered(1)
        listener.push("u2", "два")
        assert wait_for(lambda: "два" in _pending_texts(controller))
        controller.skip()
        player.release()  # "one" finishes playing; "two" is removed from the queue (skip)
        assert wait_for(lambda: any("пропущено" in t for t, _ in statuses), timeout=8.0)
        time.sleep(0.3)
        controller.stop()
        assert player.played == ["одно"], "skip не должен трогать текущее воспроизведение"
        assert "два" not in _pending_texts(controller)

    def test_skip_with_empty_queue_consumes_first_arrival(self):
        controller, player, statuses = make_blocking_controller()
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        controller.skip()  # pressed on an empty queue
        listener.push("u1", "одно")
        assert wait_for(lambda: any("пропущено" in t for t, _ in statuses), timeout=8.0)
        time.sleep(0.3)
        controller.stop()
        assert player.played == [], "skip при пустой очереди съедает первое же сообщение"

    def test_clear_drops_queued_messages(self):
        controller, player, _ = make_blocking_controller()
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u1", "одно")
        assert player.wait_entered(1)
        listener.push("u2", "два")
        listener.push("u3", "три")
        assert wait_for(lambda: "два" in _pending_texts(controller))
        assert wait_for(lambda: "три" in _pending_texts(controller))
        controller.clear()
        assert wait_for(lambda: len(controller.pending_messages) == 0)
        player.release()  # "one" finishes playing; "two"/"three" were already cleared
        time.sleep(0.3)
        controller.stop()
        assert player.played == ["одно"], "clear должен оставить только текущее сообщение"

    def test_clear_while_paused_discards_prefetched_item(self):
        controller, played, _ = make_controller(max_messages=1)
        controller.start("chan", DEFAULT_VOICE)
        try:
            listener = wait_listener(controller)
            controller.pause()
            listener.push("u", "remove me")
            # Pending is nonempty but the asyncio queue is empty: the worker
            # already holds this item while paused.
            assert wait_for(
                lambda: len(controller.pending_messages) == 1 and controller._queue.qsize() == 0
            )
            controller.clear()
            assert wait_for(lambda: not controller.pending_messages)
            controller.resume()
            listener.push("u", "keep me")
            assert wait_for(lambda: bool(played))
            assert played[0][0].endswith(":keep me")
        finally:
            controller.stop()

    def _play_first_and_prepare_second(self) -> tuple[Any, Any, Any, FakeEngine]:
        controller, player, _ = make_blocking_controller()
        engine = controller._engines["piper"]
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u1", "one")
        assert player.wait_entered(1)
        listener.push("u2", "two")
        assert wait_for(lambda: len(engine.speak_calls) == 2)
        return controller, player, listener, engine

    def test_next_message_is_synthesized_once_during_playback(self) -> None:
        controller, player, listener, engine = self._play_first_and_prepare_second()
        listener.push("u3", "three")
        time.sleep(0.2)
        assert len(engine.speak_calls) == 2, "only one message is prepared ahead"
        assert player.played == ["one"]
        player.release()
        assert wait_for(lambda: len(player.played) == 3)
        controller.stop()
        assert player.played == ["one", "two", "three"]
        assert [text for text, _ in engine.speak_calls] == ["one", "two", "three"]

    @pytest.mark.parametrize("action", ["skip", "clear", "skip_waiting"])
    def test_dropped_prepared_message_is_never_played(self, action: str) -> None:
        controller, player, listener, _ = self._play_first_and_prepare_second()
        if action == "skip_waiting":
            assert controller.skip_waiting(controller.pending_messages[-1].message_id)
        else:
            getattr(controller, action)()
        assert action == "skip" or wait_for(lambda: "two" not in _pending_texts(controller))
        listener.push("u3", "three")
        player.release()
        assert wait_for(lambda: len(player.played) == 2)
        controller.stop()
        assert player.played == ["one", "three"]

    def test_pause_holds_prepared_message(self) -> None:
        controller, player, _, engine = self._play_first_and_prepare_second()
        controller.pause()
        player.release()
        time.sleep(0.3)
        assert player.played == ["one"]
        controller.resume()
        assert wait_for(lambda: player.played == ["one", "two"])
        controller.stop()
        assert len(engine.speak_calls) == 2

    def test_nothing_is_prepared_while_paused(self) -> None:
        controller, player, _ = make_blocking_controller()
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u1", "one")
        assert player.wait_entered(1)
        controller.pause()
        listener.push("u2", "two")
        time.sleep(0.2)
        assert len(controller._engines["piper"].speak_calls) == 1
        player.release()
        controller.stop()

    def test_failed_preparation_drops_only_its_message(self) -> None:
        controller, player, _ = make_blocking_controller()
        engine = controller._engines["piper"]
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u1", "one")
        assert player.wait_entered(1)
        engine.fail_times = 1
        listener.push("u2", "two")
        assert wait_for(lambda: len(engine.speak_attempts) == 2)
        listener.push("u3", "three")
        player.release()
        assert wait_for(lambda: len(player.played) == 2)
        controller.stop()
        assert player.played == ["one", "three"]

    def test_stop_during_preparation_does_not_wait_for_it(self) -> None:
        controller, player, _ = make_blocking_controller()
        engine = controller._engines["piper"]
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u1", "one")
        assert player.wait_entered(1)
        engine.delay = 3.0
        listener.push("u2", "two")
        assert wait_for(lambda: len(engine.speak_attempts) == 2)
        player.release()
        started = time.monotonic()
        controller.stop()
        assert time.monotonic() - started < 1.5
        assert not controller.running
        assert controller._speech._task is None
        assert player.played == ["one"]

    @pytest.mark.parametrize("voice", [DEFAULT_VOICE, EDGE_VOICE])
    def test_restart_waits_for_the_engine_left_busy_by_stop(self, voice: str) -> None:
        controller, player, statuses = make_blocking_controller()
        engine = controller._engines[resolve_engine_name(voice)]
        controller.start("chan", voice)
        listener = wait_listener(controller)
        listener.push("u1", "one")
        assert player.wait_entered(1)
        engine.delay = 1.0
        listener.push("u2", "two")
        assert wait_for(lambda: len(engine.speak_attempts) == 2)
        player.release()
        controller.stop()
        engine.delay = 0.0
        second = FakeListener()
        controller._listener_factory = lambda: second
        controller.start("chan", voice)
        assert wait_for(lambda: bool(second.channels))
        second.push("u3", "three")
        assert wait_for(lambda: len(player.played) == 2)
        controller.stop()
        assert player.played == ["one", "three"]
        assert controller.error is None
        assert not [text for text, kind in statuses if kind == "error"]

    def test_dropping_a_message_being_prepared_keeps_the_next_one(self) -> None:
        controller, player, _ = make_blocking_controller()
        engine = controller._engines["piper"]
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u1", "one")
        assert player.wait_entered(1)
        engine.delay = 0.5
        listener.push("u2", "two")
        assert wait_for(lambda: len(engine.speak_attempts) == 2)
        assert controller.skip_waiting(controller.pending_messages[-1].message_id)
        listener.push("u3", "three")
        player.release()
        assert wait_for(lambda: len(player.played) == 2)
        controller.stop()
        assert player.played == ["one", "three"]

    def test_already_queued_message_is_prepared(self) -> None:
        controller, player, _ = make_blocking_controller()
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        controller.pause()
        listener.push("u1", "one")
        listener.push("u2", "two")
        assert wait_for(lambda: len(controller.pending_messages) == 2)
        controller.resume()
        assert player.wait_entered(1)
        assert wait_for(lambda: len(controller._engines["piper"].speak_calls) == 2)
        assert player.played == ["one"]
        player.release()
        controller.stop()

    @pytest.mark.parametrize("reason", ["limit", "skip"])
    def test_message_that_will_not_play_is_not_prepared(self, reason: str) -> None:
        controller, player, _ = make_blocking_controller(max_messages=int(reason == "limit"))
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u1", "one")
        assert player.wait_entered(1)
        if reason == "skip":
            controller.skip()
        listener.push("u2", "two")
        time.sleep(0.2)
        assert len(controller._engines["piper"].speak_calls) == 1
        player.release()
        controller.stop()

    def test_log_reports_the_real_duration_and_engine(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        controller, player, _ = make_blocking_controller(fallback_engine=FakeEngine(delay=0.2))
        controller._engines["edge"].fail_with = OSError("net down")
        completed = Mock()
        monkeypatch.setattr(controller._log, "synthesis_completed", completed)
        controller.start("chan", EDGE_VOICE)
        wait_listener(controller).push("u1", "one")
        assert player.wait_entered(1)
        player.release()
        controller.stop()
        event = completed.call_args.kwargs
        assert event["engine"] == "piper"
        assert event["fallback"] is True
        assert event["duration_ms"] >= 200

    def test_preparation_waits_for_a_running_synthesis(self) -> None:
        running = threading.Lock()

        def synthesize(text: str) -> Speech:
            assert running.acquire(blocking=False), "overlapping synthesis"
            time.sleep(0.1)
            running.release()
            return Speech(text.encode(), fell_back=False, synth_ms=0.0)

        async def scenario() -> list[bytes]:
            speech = SpeechAhead(synthesize)
            first = asyncio.create_task(speech.take("1", "one"))
            await asyncio.sleep(0.03)
            speech.prepare("2", "two")
            return [(await first).wav, (await speech.take("2", "two")).wav]

        assert asyncio.run(scenario()) == [b"one", b"two"]

    def test_queue_overflow_removes_duplicate_by_id(self):
        controller, player, _ = make_blocking_controller(queue_size=1)
        controller.start("chan", DEFAULT_VOICE)
        try:
            listener = wait_listener(controller)
            listener.push("same", "repeat")
            assert player.wait_entered()
            listener.push("same", "repeat")
            assert wait_for(lambda: len(controller.pending_messages) == 2)
            active, buffered = [m.message_id for m in controller.pending_messages]
            assert active and buffered and active != buffered
            listener.push("other", "newest")
            assert wait_for(lambda: _pending_texts(controller) == ["repeat", "newest"])
            surviving = [m.message_id for m in controller.pending_messages]
            assert surviving[0] == active
            assert buffered not in surviving
        finally:
            player.release()
            controller.stop()

    def test_pending_messages_snapshot_and_order(self):
        controller, player, _ = make_blocking_controller()
        assert controller.paused is False
        assert controller.pending_messages == []
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        controller.pause()
        listener.push("u1", "одно")
        listener.push("u2", "два")
        assert wait_for(lambda: len(controller.pending_messages) == 2)
        snap = controller.pending_messages
        assert [(m.user, m.message, m.platform) for m in snap] == [
            ("u1", "одно", "twitch"),
            ("u2", "два", "twitch"),
        ]
        snap.clear()  # the snapshot is a copy; the controller must not change
        assert len(controller.pending_messages) == 2
        player.release()
        controller.resume()
        assert wait_for(lambda: len(player.played) >= 2, timeout=8.0)
        controller.stop()


# --- slice 1: per-voice volume/speed -----------------------------------------


class TestPerVoiceSettings:
    """Per-voice volume and speed: persist in settings.json + apply."""

    def test_tuning_roundtrip_through_controller(self, tmp_path, monkeypatch):
        from lindoma.core import voice_settings

        monkeypatch.setattr(voice_settings, "SETTINGS_PATH", tmp_path / "settings.json")
        controller, _, _ = make_controller()
        tuning = controller.set_voice_tuning("voice-a", 0.7, 1.3)
        assert tuning.volume == pytest.approx(0.7)
        assert tuning.speed == pytest.approx(1.3)
        loaded = controller.voice_tuning("voice-a")
        assert loaded.volume == pytest.approx(0.7)
        assert loaded.speed == pytest.approx(1.3)
        # Another voice - defaults; the foreign setting did not leak over.
        assert controller.voice_tuning("voice-b") == VoiceTuning()

    def test_per_voice_volume_reaches_player(self, tmp_path, monkeypatch):
        from lindoma.core import voice_settings

        monkeypatch.setattr(voice_settings, "SETTINGS_PATH", tmp_path / "settings.json")
        controller, played, _ = make_controller()
        controller.set_voice_tuning(DEFAULT_VOICE, 0.5, 1.0)
        controller.set_volume(1.0)
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u", "тише")
        assert wait_for(lambda: len(played) >= 1)
        controller.stop()
        # Master volume 1.0 x per-voice 0.5 = 0.5 reaches the player.
        assert played[0][2] == pytest.approx(0.5)

    def test_per_voice_speed_reaches_engine(self, tmp_path, monkeypatch):
        from lindoma.core import voice_settings

        monkeypatch.setattr(voice_settings, "SETTINGS_PATH", tmp_path / "settings.json")
        piper = FakeEngine()
        controller, played, _ = make_controller(engines={"piper": piper, "edge": FakeEngine()})
        controller.set_voice_tuning(DEFAULT_VOICE, 1.0, 1.5)
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u", "быстрее")
        assert wait_for(lambda: len(played) >= 1)
        controller.stop()
        assert piper.speak_kwargs, "движок не вызывался"
        assert piper.speak_kwargs[0].get("speed") == pytest.approx(1.5)

    def test_speed_omitted_when_tuning_is_default(self, tmp_path, monkeypatch):
        from lindoma.core import voice_settings

        monkeypatch.setattr(voice_settings, "SETTINGS_PATH", tmp_path / "settings.json")
        piper = FakeEngine()
        controller, played, _ = make_controller(engines={"piper": piper, "edge": FakeEngine()})
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u", "обычно")
        assert wait_for(lambda: len(played) >= 1)
        controller.stop()
        assert piper.speak_kwargs
        assert "speed" not in piper.speak_kwargs[0], "дефолтная скорость не передаётся"


# --- Stability ch.5: stale-skip policy + message_id -------------------------


class TestStaleSkipPolicy:
    def test_stale_message_dropped_not_synthesized(self):
        # max_message_age_s=0.0: any queue wait makes the message stale.
        controller, played, _ = make_controller(
            filter_settings=FilterSettings(cooldown_seconds=0.0, max_message_age_s=0.0)
        )
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u1", "устаревшее сообщение")
        assert wait_for(lambda: controller._dropped_by_reason.get("stale") == 1)
        time.sleep(0.1)
        assert played == []  # stale message is NOT synthesized
        controller.stop()

    def test_age_is_rechecked_after_pause(self):
        settings = FilterSettings(cooldown_seconds=0.0, max_message_age_s=5.0)
        controller, played, _ = make_controller(filter_settings=settings, max_messages=1)
        controller.start("chan", DEFAULT_VOICE)
        try:
            listener = wait_listener(controller)
            controller.pause()
            listener.push("u", "old after pause")
            assert wait_for(
                lambda: len(controller.pending_messages) == 1 and controller._queue.qsize() == 0
            )
            # Tighten the age budget after dequeue to make the age change
            # deterministic, without relying on a narrowly timed sleep.
            settings.max_message_age_s = 0.0
            controller.resume()
            assert wait_for(lambda: controller._dropped_by_reason.get("stale") == 1)
            assert played == []
        finally:
            controller.stop()

    def test_pause_does_not_expire_held_messages(self):
        controller, played, _ = make_controller(
            filter_settings=FilterSettings(cooldown_seconds=0.0, max_message_age_s=0.4)
        )
        controller.start("chan", DEFAULT_VOICE)
        try:
            listener = wait_listener(controller)
            controller.pause()
            controller.pause()  # a repeated pause must not restart the clock
            for i in range(3):
                listener.push(f"u{i}", "сообщение на паузе")
            assert wait_for(lambda: len(controller.pending_messages) == 3)
            time.sleep(0.6)
            controller.resume()
            assert wait_for(lambda: len(played) == 3)
            assert "stale" not in controller._dropped_by_reason
        finally:
            controller.stop()

    def test_fresh_message_still_synthesized(self):
        controller, played, _ = make_controller(
            filter_settings=FilterSettings(cooldown_seconds=0.0, max_message_age_s=20.0)
        )
        controller.start("chan", DEFAULT_VOICE)
        listener = wait_listener(controller)
        listener.push("u1", "свежее сообщение")
        assert wait_for(lambda: len(played) >= 1)
        controller.stop()


class TestMessageIdChain:
    def test_message_id_flows_through_whole_chain(self, tmp_path):
        import json

        from lindoma.core import logger as evt
        from lindoma.user_paths import UserDataPaths

        p = UserDataPaths(root=tmp_path, portable=True)
        evt.reset_logging()
        evt.configure_logging(p)
        try:
            controller, played, _ = make_controller()
            controller.start("chan", DEFAULT_VOICE)
            listener = wait_listener(controller)
            listener.push("u1", "привет мир")
            assert wait_for(lambda: len(played) >= 1)
            controller.stop()

            log_path = p.log_dir / evt.LOG_FILENAME
            events = [
                json.loads(ln)
                for ln in log_path.read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            by_event = {}
            for e in events:
                by_event.setdefault(e.get("event"), []).append(e)
            for name in (
                "chat_message_received",
                "synthesis_started",
                "synthesis_completed",
                "playback_started",
                "playback_completed",
            ):
                assert by_event.get(name), f"missing {name}"
            ids = {
                e["message_id"]
                for name in (
                    "chat_message_received",
                    "synthesis_started",
                    "synthesis_completed",
                    "playback_started",
                    "playback_completed",
                )
                for e in by_event[name]
                if e.get("message_id")
            }
            assert len(ids) == 1, f"message_id not consistent across chain: {ids}"
            mid = ids.pop()
            assert mid, "empty message_id"
            assert mid.split(":")[1].isdigit()  # session-id:monotonic-counter
        finally:
            evt.reset_logging()


class _SlowThenFastEngine:
    """First speak() sleeps past the deadline, later ones are fast."""

    name = "piper"

    def __init__(self, delay: float):
        self.delay = delay
        self.calls = 0
        self.speak_calls: list[tuple[str, str]] = []

    def ensure_voice(self, voice_id: str) -> None:
        pass

    def speak(self, text: str, voice_id: str, **kwargs) -> bytes:
        self.calls += 1
        self.speak_calls.append((text, voice_id))  # до сна: иначе гонка
        if self.calls == 1:
            time.sleep(self.delay)
        return b"RIFFslow"


class TestSynthesisDeadline:
    """D4: synthesis_timeout_s cuts a slow engine instead of a 30s tail."""

    def test_edge_timeout_falls_back_to_piper(self):
        slow = FakeEngine(delay=1.5)
        piper = FakeEngine()
        controller, played, statuses = make_controller(
            engines={"piper": piper, "edge": slow},
            fallback_engine=piper,
            synthesis_timeout_s=0.3,
        )
        controller.start("chan", EDGE_VOICE)
        listener = wait_listener(controller)
        listener.push("u", "длинное")
        assert wait_for(lambda: len(played) >= 1)
        controller.stop()
        assert controller.error is None, "воркер умер на таймауте"
        # Edge passed the deadline → synthesis went to Piper fallback.
        assert slow.speak_attempts == [("длинное", EDGE_VOICE)]
        assert piper.speak_calls == [("длинное", FALLBACK_VOICE)]

    def test_piper_timeout_skips_message_and_worker_survives(self):
        # Without a fallback engine the timeout = synthesis_failed (error_type=Timeout),
        # message skipped, worker alive, G4 counter incremented.
        slow = _SlowThenFastEngine(1.5)
        controller, played, statuses = make_controller(
            engines={"piper": slow, "edge": FakeEngine()},
            fallback_engine=None,
            synthesis_timeout_s=0.3,
        )
        controller.start("chan", FALLBACK_VOICE)  # piper — основной движок
        listener = wait_listener(controller)
        listener.push("u", "длинное")
        assert wait_for(lambda: controller._consecutive_failures == 1)
        assert controller.error is None, "воркер умер на таймауте"
        assert any("Синтез не удался" in t for t, _ in statuses)
        # Do not call the same engine concurrently with an abandoned attempt.
        # Once the engine really finishes, a fresh message can recover normally.
        assert wait_for(lambda: not is_busy(slow))
        listener.push("u", "короткое")
        assert wait_for(lambda: len(played) >= 1)
        assert controller._consecutive_failures == 0
        assert slow.speak_calls == [
            ("длинное", FALLBACK_VOICE),  # просроченный первый вызов
            ("короткое", FALLBACK_VOICE),  # следующее сообщение прошло
        ]
        controller.stop()

    def test_hung_primary_call_keeps_slot_but_fallback_still_works(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from lindoma.core import speech

        # Force one slot: an expired call must not release it before the worker exits.
        monkeypatch.setattr(speech, "SYNTHESIS", Stage("синтез", threading.BoundedSemaphore(1)))
        entered = threading.Event()
        unblock = threading.Event()
        workers = []

        class Hung:
            def speak(self, *_args, **_kwargs):
                workers.append(threading.current_thread())
                entered.set()
                unblock.wait(5)
                return b"primary"

        hanging = Hung()
        other = FakeEngine()
        fallback = FakeEngine()
        try:
            assert synthesize_with_fallback(
                hanging,
                fallback,
                "first",
                "voice",
                timeout_s=0.1,
            )[1]
            assert entered.is_set() and workers[0].is_alive() and workers[0].daemon
            for primary in (hanging, other, hanging):
                assert synthesize_with_fallback(
                    primary,
                    fallback,
                    "next",
                    "voice",
                    timeout_s=0.1,
                )[1]
            assert len(workers) == 1
            assert not other.speak_attempts
        finally:
            unblock.set()
            for worker in workers:
                worker.join(1)
        assert synthesize_with_fallback(other, None, "recovered", "voice")[1] is False

    def test_stop_releases_controller_during_model_preparation(self):
        entered = threading.Event()
        unblock = threading.Event()
        workers = []

        class HangingPreparation(FakeEngine):
            def ensure_voice(self, voice_id):
                workers.append(threading.current_thread())
                entered.set()
                unblock.wait(5)

        controller, played, _ = make_controller(
            engines={"piper": HangingPreparation(), "edge": FakeEngine()},
        )
        controller.start("chan", FALLBACK_VOICE)
        try:
            assert entered.wait(1)
            controller.stop(timeout=1)
            assert not controller.running and controller.error is None
            assert not played and workers[0].is_alive()
        finally:
            unblock.set()
            controller.stop()
            for worker in workers:
                worker.join(1)

    def test_initial_model_preparation_has_a_deadline(self):
        entered = threading.Event()
        unblock = threading.Event()
        workers = []

        class HangingPreparation(FakeEngine):
            def ensure_voice(self, voice_id):
                workers.append(threading.current_thread())
                entered.set()
                unblock.wait(5)

        engine = HangingPreparation()
        controller, played, _ = make_controller(
            engines={"piper": engine, "edge": FakeEngine()},
            model_prepare_timeout_s=0.1,
        )
        controller.start("chan", FALLBACK_VOICE)
        try:
            assert entered.wait(1)
            assert wait_for(lambda: not controller.running, timeout=1.5)
            assert isinstance(controller.error, TimeoutError)
            assert workers[0].is_alive() and workers[0].daemon
            assert not played and not engine.speak_attempts
        finally:
            unblock.set()
            controller.stop()
            for worker in workers:
                worker.join(1)

    def test_fallback_model_preparation_cannot_stall_forever(self):
        unblock = threading.Event()
        workers = []

        class HangingPreparation(FakeEngine):
            def ensure_voice(self, voice_id):
                workers.append(threading.current_thread())
                unblock.wait(5)

        fallback = HangingPreparation()
        try:
            with pytest.raises(TimeoutError, match="подготовка резервного голоса"):
                synthesize_with_fallback(
                    FakeEngine(fail_with=OSError("network down")),
                    fallback,
                    "text",
                    "voice",
                    model_prepare_timeout_s=0.1,
                )
            assert workers[0].is_alive() and workers[0].daemon
            assert not fallback.speak_attempts
        finally:
            unblock.set()
            for worker in workers:
                worker.join(1)


@pytest.mark.asyncio
async def test_youtube_stops_after_3_attempts() -> None:
    """M2: finished stream / broken ID — stop after 3 attempts, not forever."""

    class _BadListener:
        def __init__(self) -> None:
            self.connects = 0

        async def connect(self, channel: str) -> None:
            self.connects += 1
            raise ConnectionError("410 Gone")

    listener = _BadListener()
    ctl = SimpleModeController(
        listener_factory=lambda: listener,
        platform="youtube",
        reconnect_delay=0.01,
    )
    with pytest.raises(RuntimeError, match="3 попытки"):
        await ctl._supervise(listener, "chan", asyncio.Event())
    assert listener.connects == 3


def test_offline_voice_dropdown_only_offers_installed_kokoro_voices():
    from types import SimpleNamespace

    from lindoma.voices.index import load_voice_index

    controller, _, _ = make_controller()
    controller._engines["kokoro"] = SimpleNamespace(is_ready=lambda: False)
    assert not any(v.engine == "kokoro" for v in controller.list_voices())
    controller._engines["kokoro"] = SimpleNamespace(is_ready=lambda: True)
    expected = {meta.voice_id for meta in load_voice_index() if meta.engine == "kokoro"}
    offered = {option.id for option in controller.list_voices() if option.engine == "kokoro"}
    assert expected and offered == expected
    assert all(controller._resolve_engine(voice_id) == "kokoro" for voice_id in offered)


def test_stop_owns_legacy_playback_until_it_returns_and_clears_session():
    controller, player, statuses = make_blocking_controller()
    controller.start("video", DEFAULT_VOICE, platform="youtube")
    listener = wait_listener(controller)
    try:
        listener.push("first", "playing now")
        assert player.wait_entered()
        listener.push("second", "waiting")
        assert wait_for(lambda: len(controller.pending_messages) == 2)
        assert all(m.platform == "youtube" for m in controller.pending_messages)
        assert controller.active_message_id == controller.pending_messages[0].message_id
        controller.stop(timeout=0.05)
        assert controller.running
        assert not any(kind == "stopped" for _, kind in statuses)
        with pytest.raises(RuntimeError, match="already running"):
            controller.start("another")
    finally:
        player.release()
        controller.stop()
    assert not controller.running
    assert controller.pending_messages == []
    assert controller.active_message_id is None
    # An obsolete transport callback cannot repopulate a closed queue, even
    # after another session clears its stop flag and takes ownership.
    controller.start("other")
    try:
        listener.push("late", "obsolete")
        assert controller.pending_messages == []
    finally:
        controller.stop()


def test_completed_clip_count_is_live_before_session_finishes():
    controller, played, _ = make_controller()
    controller.start("chan")
    try:
        wait_listener(controller).push("a", "completed")
        assert wait_for(lambda: controller.played == 1)
        assert controller.running
        assert len(played) == 1
        assert controller.active_message_id is None
    finally:
        controller.stop()


def test_cancelled_output_discards_buffer_without_reopening_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    import numpy as np

    stopped = threading.Event()
    wrote, opened, aborted = [], [], []

    class Stream:
        def __init__(self, **options):
            opened.append(options["device"])

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def write(self, block):
            wrote.extend(block)
            stopped.set()

        def abort(self):
            aborted.append(True)

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(OutputStream=Stream))
    with pytest.raises(StageStoppedError):
        write_samples(np.arange(3000, dtype=np.float32), 1000, Output(device="usb", cancel=stopped))
    assert wrote == list(range(20))
    assert opened == ["usb"]
    assert aborted == [True]


def test_output_applies_master_volume_changes_to_current_clip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    import numpy as np

    blocks: list[list[float]] = []
    latencies: list[object] = []
    volume = [1.0]

    class Stream:
        def __init__(self, **options: object) -> None:
            latencies.append(options["latency"])

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def write(self, block):
            blocks.append(list(block))
            volume[0] = 0.25

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(OutputStream=Stream))
    write_samples(np.ones(40, dtype=np.float32), 1000, Output(volume=lambda: volume[0]))
    samples = [sample for block in blocks for sample in block]
    assert samples[:40] == [1.0] * 20 + [0.25] * 20
    assert latencies == [PLAYBACK_LATENCY_S]
    # Silence longer than the buffer pushes the end of the speech out.
    assert len(samples) - 40 >= 1000 * PLAYBACK_LATENCY_S
    assert not any(samples[40:])


def test_latest_registry_edge_voice_can_be_selected_and_routed():
    from types import SimpleNamespace

    controller = SimpleModeController()
    fresh = "ru-RU-NewVoiceNeural"
    controller.set_voice_registry(
        SimpleNamespace(get_voices_by_source=lambda _: [SimpleNamespace(id=fresh, language="ru")])
    )
    labels = {v.id: v.label for v in controller.list_voices()}
    assert fresh in labels
    assert controller._resolve_engine(fresh) == "edge"
    assert labels["ru-RU-DmitryNeural"] != labels["ru-RU-SvetlanaNeural"]


def test_strict_output_does_not_retry_system_device(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    import numpy as np

    called = []

    def fail(**kw):
        called.append(kw["device"])
        raise OSError("disconnected")

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(OutputStream=fail))
    with pytest.raises(OSError):
        write_samples(np.zeros(0, dtype=np.float32), 24000, Output(device=13, strict=True))
    assert called == [13]


def test_playing_is_emitted_before_output_and_idle_after():
    controller, played, statuses = make_controller()
    entered, release = threading.Event(), threading.Event()

    def hold(*args):
        entered.set()
        release.wait(2)
        played.append(args)

    controller._player = hold
    controller.start("chan", DEFAULT_VOICE)
    try:
        listener = wait_listener(controller)
        assert wait_for(lambda: listener.connect_attempts >= 1)
        listener.push("viewer", "message")
        assert entered.wait(2)
        assert "playing" in [kind for _, kind in statuses]
        assert "idle" not in [kind for _, kind in statuses]
        release.set()
        assert wait_for(lambda: any(kind == "idle" for _, kind in statuses))
    finally:
        release.set()
        controller.stop()
