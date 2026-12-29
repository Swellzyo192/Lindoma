"""Speech for one voice without a chat session, and the default audio output."""

from __future__ import annotations

import asyncio
import sys
import threading
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest
from aiohttp import ClientError
from edge_tts.exceptions import NoAudioReceived

from lindoma.chat.listeners import ChatEventListener, ChatMessage
from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.speech import Speaker
from lindoma.tts.edge_engine import EdgeTTSEngine
from lindoma.voices.engines import ENGINES

if TYPE_CHECKING:
    from types import TracebackType


class Engine:
    """Speaks the text as bytes; can fail or require a voice to be loaded."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.loaded: list[str] = []
        self.options: list[dict[str, float]] = []

    def ensure_voice(self, voice_id: str) -> None:
        self.loaded.append(voice_id)

    def speak(self, text: str, _voice_id: str, **options: float) -> bytes:
        if self.error is not None:
            raise self.error
        self.options.append(options)
        return text.encode()


def test_speaker_works_without_a_session() -> None:
    engine = Engine()
    speaker = Speaker(ENGINES["piper"], engine, "voice")
    speaker.load()
    speech = speaker.synthesize("hello", speed=1.5)
    assert (speech.wav, speech.fell_back) == (b"hello", False)
    assert engine.loaded == ["voice"]
    assert engine.options == [{"speed": 1.5}]


def test_only_a_cloud_voice_is_replaced_by_the_fallback() -> None:
    broken, fallback = Engine(OSError("down")), Engine()
    cloud = Speaker(ENGINES["edge"], broken, "voice", fallback_engine=fallback)
    assert cloud.synthesize("hello").fell_back
    local = Speaker(ENGINES["kokoro"], broken, "voice", fallback_engine=fallback)
    with pytest.raises(OSError, match="down"):
        local.synthesize("hello")


def test_phrase_after_a_slow_one_waits_for_the_engine() -> None:
    finish = threading.Event()

    class SlowOnce:
        def speak(self, text: str, _voice_id: str, **_options: float) -> bytes:
            if text == "slow":
                finish.wait(5)
            return text.encode()

    speaker = Speaker(ENGINES["piper"], SlowOnce(), "voice", synthesis_timeout_s=0.5)
    with pytest.raises(TimeoutError):
        speaker.synthesize("slow", speed=1.0)
    threading.Timer(0.1, finish.set).start()
    assert speaker.synthesize("next", speed=1.0).wav == b"next"


class OneMessageListener:
    """Delivers one message as soon as the session connects."""

    def set_event_listener(self, events: ChatEventListener) -> None:
        self.events = events

    async def connect(self, _channel: str) -> None:
        assert self.events.on_message is not None
        self.events.on_message(ChatMessage("u", "hi", datetime.now(UTC), "twitch"))

    async def disconnect(self) -> None:
        return

    async def wait_disconnected(self) -> None:
        await asyncio.Event().wait()


def test_session_plays_on_the_sound_device_with_the_master_volume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    heard: list[float] = []
    finished = threading.Event()

    class Stream:
        def __init__(self, **_options: object) -> None:
            pass

        def __enter__(self) -> None:
            return None

        def __exit__(
            self,
            _type: type[BaseException] | None,
            _error: BaseException | None,
            _traceback: TracebackType | None,
        ) -> None:
            finished.set()

        def write(self, block: list[float]) -> None:
            heard.extend(block)

    def read(_source: object, dtype: str) -> tuple[Any, int]:
        return np.ones(10, dtype=dtype), 1000

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(OutputStream=Stream))
    monkeypatch.setitem(sys.modules, "soundfile", SimpleNamespace(read=read))
    controller = SimpleModeController(
        engines={"piper": Engine()},
        listener_factory=OneMessageListener,
        filter_settings=FilterSettings(cooldown_seconds=0.0),
        max_messages=1,
    )
    controller.set_volume(0.5)
    controller.start("channel")
    try:
        assert finished.wait(5)
        # The sound-device callback can finish before the worker records playback.
        assert controller.wait(5) is None
        assert not controller.running
        assert controller.error is None
        assert controller.played == 1
        assert heard[:10] == [0.5] * 10
    finally:
        controller.stop()


@pytest.mark.parametrize("error", [ClientError("offline"), NoAudioReceived("empty")])
def test_failure_of_the_edge_service_is_a_connection_error(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    async def fail(_text: str, _voice_id: str, _rate: str) -> bytes:
        raise error

    monkeypatch.setattr(EdgeTTSEngine, "_stream_mp3", staticmethod(fail))
    with pytest.raises(ConnectionError, match=str(error)):
        EdgeTTSEngine().speak("text", "en-US-AriaNeural")
