"""A running chat session with a fake engine, chat and sound device."""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, BinaryIO, Self

import numpy as np

from lindoma.chat.listeners import ChatEventListener, ChatMessage
from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import SimpleModeController

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import TracebackType

    import pytest

VOICE = "ru_RU-irina-medium"
SILERO_VOICE = "silero_ru_baya"


def wait_for(condition: Callable[[], object], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.002)
    return False


class Engine:
    """Speaks the text as bytes; ``hold`` keeps every synthesis running."""

    has_warm_worker = True

    def __init__(self) -> None:
        self.spoken: list[str] = []
        self.errors: dict[str, Exception] = {}
        self.free = threading.Event()
        self.free.set()

    def hold(self) -> None:
        self.free.clear()

    def ensure_voice(self, _voice_id: str) -> None:
        return

    def warm_up(self, _voice_id: str, _cancel: threading.Event) -> None:
        return

    def speak(self, text: str, _voice_id: str, **_options: object) -> bytes:
        self.spoken.append(text)
        self.free.wait(5)
        if text in self.errors:
            raise self.errors[text]
        return text.encode()

    def cancel(self) -> None:
        self.free.set()

    close = cancel


class Chat:
    """A chat listener that stays connected until ``end``."""

    def __init__(self) -> None:
        self.connected = threading.Event()
        self._over = asyncio.Event()
        self.fatal_disconnect_reason: str | None = None

    def set_event_listener(self, events: ChatEventListener) -> None:
        self.events = events

    async def connect(self, _channel: str) -> None:
        self._loop = asyncio.get_running_loop()
        self.connected.set()

    async def disconnect(self) -> None:
        return

    async def wait_disconnected(self) -> bool:
        await self._over.wait()
        return self.fatal_disconnect_reason is None

    def end(self) -> None:
        self._loop.call_soon_threadsafe(self._over.set)

    def push(self, text: str) -> None:
        assert self.events.on_message is not None
        self.events.on_message(ChatMessage("viewer", text, datetime.now(UTC), "twitch"))


class Speakers:
    """The sound device. ``hold`` makes clips play until they are released or aborted."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.started: list[str] = []
        self.finished: list[str] = []
        self.free = threading.Event()
        self.free.set()

        def open_stream(**_options: object) -> _Clip:
            return _Clip(self, self.started[-1])

        sound = SimpleNamespace(OutputStream=open_stream)
        monkeypatch.setitem(sys.modules, "sounddevice", sound)
        monkeypatch.setitem(sys.modules, "soundfile", SimpleNamespace(read=self._read))

    def hold(self) -> None:
        self.free.clear()

    def _read(self, source: BinaryIO, dtype: str) -> tuple[Any, int]:
        self.started.append(source.read().decode())
        return np.ones(20_000, dtype=dtype), 1000


class _Clip:
    def __init__(self, speakers: Speakers, text: str) -> None:
        self._speakers = speakers
        self._text = text
        self._aborted = False

    def __enter__(self) -> None:
        return None

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _error: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        if not self._aborted:
            self._speakers.finished.append(self._text)

    def write(self, _block: object) -> None:
        self._speakers.free.wait(0.02)

    def abort(self) -> None:
        self._aborted = True


class Session:
    """A controller connected to the fakes. Use it as a context manager."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        voice: str = VOICE,
        platform: str = "twitch",
        settings: FilterSettings | None = None,
    ) -> None:
        self.voice = voice
        self.platform = platform
        self.engine = Engine()
        self.chat = Chat()
        self.speakers = Speakers(monkeypatch)
        self.statuses: list[tuple[str, str]] = []
        self.controller = SimpleModeController(
            engines={"piper": self.engine, "silero": self.engine},
            listener_factory=lambda: self.chat,
            on_status=lambda text, kind: self.statuses.append((text, kind)),
            filter_settings=settings or FilterSettings(cooldown_seconds=0.0),
            join_timeout=5.0,
        )

    def __enter__(self) -> Self:
        self.controller.start("channel_one", self.voice, platform=self.platform)
        assert self.chat.connected.wait(5)
        return self

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _error: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.controller.stop()
        self.engine.cancel()

    def push(self, *texts: str) -> None:
        for text in texts:
            self.chat.push(text)
