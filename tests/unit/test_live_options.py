"""Saved speech options reach live admission; they do not enable themselves in Test Chat."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from lindoma.chat.listeners import ChatMessage
from lindoma.core import author_speech
from lindoma.core.message_filters import MessageFilter
from lindoma.core.queue_settings import load_queue_settings
from lindoma.core.runtime import SimpleModeController
from lindoma.ui.author_settings import AuthorSettings
from lindoma.ui.performance_section import PerformanceSection

if TYPE_CHECKING:
    from lindoma.core.message_queue import QueueItem


def test_independent_viewers_stay_separate_when_announcing_names() -> None:
    performance = PerformanceSection()
    assert not performance.group_duplicates.isChecked()
    performance.group_duplicates.click()
    performance.group_window.setValue(5)
    performance.save_button.click()
    names = AuthorSettings()
    assert names.mode.currentData() == author_speech.AuthorMode.NEVER
    names.mode.setCurrentIndex(names.mode.findData(author_speech.AuthorMode.ALWAYS.value))
    names.save_button.click()
    controller = SimpleModeController()
    controller._queue_settings = load_queue_settings()
    controller._load_admission_settings()
    assert controller._queue_settings.group_window_s == 5
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    receive = controller._make_handler(queue)
    for name in ("Alice", "Bob"):
        receive(ChatMessage(name, "identical", datetime.now(UTC), "twitch"))
    assert [m.group_count for m in controller.pending_messages] == [1, 1]
    assert not controller.drop_counts


def test_russian_voices_omit_unreadable_author_without_losing_body() -> None:
    speaker = author_speech.AuthorAnnouncements(author_speech.AuthorMode.ALWAYS, MessageFilter())
    target = author_speech.SpeechTarget("silero", "silero_ru_aidar", 500)
    assert speaker.utterance("привет", "ОлегΩ", None, target) == ("привет", None)
