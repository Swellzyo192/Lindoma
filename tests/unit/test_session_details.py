"""Session details that other tests run through but do not check."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

from lindoma.chat.listeners import ChatEventListener, ChatMessage, YouTubeListener
from lindoma.core.message_filters import FilterSettings, load_filter_settings
from lindoma.core.runtime import DEFAULT_VOICE, SimpleModeController
from lindoma.voices.model import VoiceFilter
from lindoma.voices.registry import VoiceRegistry

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


class SilentEngine:
    def speak(self, *_args: object, **_kwargs: object) -> bytes:
        return b"RIFF"


class OneMessageListener:
    """Deliver one message, then stay connected."""

    connected = True
    fatal_disconnect_reason = None

    def __init__(self) -> None:
        self.events = ChatEventListener()

    def set_event_listener(self, events: ChatEventListener) -> None:
        self.events = events

    async def connect(self, _channel: str) -> None:
        assert self.events.on_message is not None
        self.events.on_message(ChatMessage("viewer", "hello", datetime.now(UTC), "twitch"))

    async def wait_disconnected(self) -> None:
        await asyncio.Event().wait()

    async def disconnect(self) -> None:
        return None


def wait_for(condition: Callable[[], object]) -> bool:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


@pytest.mark.parametrize(("limit", "reason"), [(0, "user"), (1, "completed")])
def test_log_says_why_the_session_ended(limit: int, reason: str) -> None:
    played: list[bytes] = []

    def play(wav: bytes, _volume: float) -> None:
        played.append(wav)

    controller = SimpleModeController(
        engines={"piper": SilentEngine()},
        listener_factory=OneMessageListener,
        player=play,
        filter_settings=FilterSettings(cooldown_seconds=0.0),
        max_messages=limit,
    )
    log = MagicMock()
    controller._log = log
    controller.start("channel", DEFAULT_VOICE)
    assert wait_for(lambda: played)
    if reason == "user":
        controller.stop()
    assert wait_for(lambda: not controller.running)
    assert log.session_stopped.call_args.kwargs["reason"] == reason


def test_edge_voice_label_names_the_language() -> None:
    labels = {voice.id: voice.label for voice in SimpleModeController().list_voices()}
    assert labels["ru-RU-SvetlanaNeural"] == "Svetlana (Edge, ru, облако)"


def test_recommended_voices_start_with_russian_then_english(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = VoiceRegistry(tmp_path)
    sample = registry.get_all_voices()[0]
    wanted = [("ru", "Anna"), ("ru", "boris"), ("en", "Adam"), ("af", "Zed"), ("ja", "Aoi")]
    voices = [replace(sample, language=language, name=name) for language, name in wanted]
    monkeypatch.setattr(registry, "get_all_voices", lambda: voices[::-1])
    for chosen in (None, VoiceFilter()):
        found = [(voice.language, voice.name) for voice in registry.filter_voices(chosen)]
        assert found == wanted


def test_zero_message_age_falls_back_to_the_default(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"filters": {"max_message_age_s": 0}}', encoding="utf-8")
    assert load_filter_settings(path).max_message_age_s == FilterSettings().max_message_age_s


def test_youtube_forgets_seen_messages_only_for_another_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = SimpleNamespace(id="same-id", message="hello", author=SimpleNamespace(name="viewer"))

    def create(*_args: object, **_kwargs: object) -> MagicMock:
        chat = MagicMock()
        chat.is_alive.return_value = True
        chat.get.return_value = SimpleNamespace(items=[item])
        return chat

    monkeypatch.setattr("pytchat.create", create)
    received: list[ChatMessage] = []
    listener = YouTubeListener()
    listener.set_event_listener(ChatEventListener(on_message=received.append))

    async def watch(stream: str) -> int:
        await listener.connect(stream)
        await asyncio.sleep(0.3)
        await listener.disconnect()
        return len(received)

    async def scenario() -> list[int]:
        return [await watch(stream) for stream in ("first", "first", "second")]

    assert asyncio.run(scenario()) == [1, 1, 2]
