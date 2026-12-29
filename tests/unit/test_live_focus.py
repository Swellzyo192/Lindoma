"""Focus is an admission policy on the whole moderated live message, not TTS."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from lindoma.chat.listeners import ChatMessage
from lindoma.core import focus_mode
from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import SimpleModeController

if TYPE_CHECKING:
    from collections.abc import Callable

    from lindoma.core.message_queue import QueueItem


def policy() -> focus_mode.FocusSettings:
    return focus_mode.FocusSettings(
        enabled=True,
        twitch_aliases=("streamer",),
        youtube_aliases=("café", "two.words"),
        prefixes=("question",),
    )


def message(user: str, text: str) -> ChatMessage:
    return ChatMessage(user, text, datetime.now(UTC), "twitch")


@pytest.mark.parametrize(
    ("platform", "text", "accepted"),
    [
        ("twitch", "Hello @sTReamer!", True),
        ("youtube", "Hello @cafe\u0301", True),
        ("youtube", "Hello @streamer", False),
        ("youtube", "@two.words hello", True),
        ("twitch", "@streamer2", False),
        ("twitch", "note a@streamer.com", False),
        ("twitch", "custom://host/@streamer", False),
        ("twitch", "notes.example/path/@streamer", False),
        ("twitch", "custom：／／opaque?@streamer", False),
        ("twitch", "custom：//opaque?@streamer", False),
        ("twitch", "custom:／／opaque?@streamer", False),
        ("twitch", "notes．invalid?@streamer", False),
        ("twitch", "ＭＡＩＬＴＯ：?@streamer", False),
        ("youtube", "custom：／／opaque?@café", False),
        ("youtube", "notes．invalid?@two.words", False),
        ("twitch", "Hello @streamer！", True),
        ("twitch", "custom：／／opaque?@streamer and @streamer", True),
        ("youtube", "Hello @café。", True),
        ("youtube", "Hello @ｃａｆé", False),
        ("twitch", "QUESTION: hi", True),
        ("twitch", "questionnaire", False),
        ("twitch", "question.com/path", False),
        ("twitch", "yes question", False),
    ],
)
def test_exact_addresses(platform: str, text: str, *, accepted: bool) -> None:
    assert focus_mode.matches(text, policy(), platform) == accepted


def test_focus_does_not_replace_moderation_or_lose_late_mentions() -> None:
    settings = FilterSettings(
        swear_words=["marker"],
        swear_mode="replace",
        swear_replacement="question",
        cooldown_seconds=100,
        stream_text_limit=12,
    )
    ctrl = SimpleModeController(filter_settings=settings)
    ctrl.set_focus(policy())
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    receive = ctrl._make_handler(queue)
    receive(message("alice", "marker nice"))
    receive(message("alice", "hello friend @streamer"))
    receive(message("alice", "@streamer another"))
    receive(message("eve", "@streamer marker"))
    assert [row.message for row in ctrl.pending_messages] == ["hello friend", "@streamer qu"]
    assert ctrl.drop_counts == {"focus_filtered": 1, "cooldown": 1}


@pytest.mark.parametrize(("platform", "alias"), [("twitch", "streamer"), ("youtube", "café")])
def test_url_separator_variants_do_not_enqueue_or_consume_cooldown(
    platform: str, alias: str
) -> None:
    controller = SimpleModeController(
        platform=platform, filter_settings=FilterSettings(cooldown_seconds=100)
    )
    controller.set_focus(policy())
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    receive = controller._make_handler(queue)
    valid = f"hello @{alias}！"
    for text in (f"custom：／／opaque?@{alias}", valid, f"@{alias} another"):
        receive(ChatMessage("fixture", text, datetime.now(UTC), platform))
    assert [row.message for row in controller.pending_messages] == [valid]
    assert controller.drop_counts == {"focus_filtered": 1, "cooldown": 1}


def test_focus_admission_snapshot_precedes_deferred_enqueue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller = SimpleModeController(filter_settings=FilterSettings(cooldown_seconds=0))
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    work: list[Callable[[], None]] = []

    def defer(callback: Callable[..., None], *args: object) -> bool:
        work.append(lambda: callback(*args))
        return True

    monkeypatch.setattr(controller, "_call_in_loop", defer)
    receive = controller._make_handler(queue)
    receive(message("alice", "first"))
    controller.set_focus(policy())
    receive(message("bob", "second"))
    controller.set_focus(focus_mode.FocusSettings())
    for deliver in work:
        deliver()
    assert [row.message for row in controller.pending_messages] == ["first"]
    assert controller.drop_counts == {"focus_filtered": 1}


def test_saved_invalid_or_empty_targets_and_platforms_are_safe() -> None:
    assert not focus_mode.load().enabled
    assert not focus_mode.save(focus_mode.FocusSettings(enabled=True)).enabled
    assert focus_mode.save(policy()) == focus_mode.load() == policy()
    assert focus_mode.matches(
        "hello", focus_mode.FocusSettings(enabled=True, twitch_aliases=("streamer",)), "youtube"
    )
    for bad in (
        focus_mode.FocusSettings(enabled=True, twitch_aliases=("bad name",)),
        focus_mode.FocusSettings(enabled=True, prefixes=("a" * 33,)),
        focus_mode.FocusSettings(enabled=True, prefixes=("a",) * 9),
    ):
        with pytest.raises(focus_mode.InvalidFocusError):
            focus_mode.save(bad)
    assert focus_mode.load() == policy()


def test_inline_settings_save_then_toggle_for_new_arrivals() -> None:
    from lindoma.ui.focus_panel import FocusPanel

    ctrl = SimpleModeController()
    panel = FocusPanel(ctrl)
    assert not panel.toggle.isEnabled()
    assert panel.editor.isHidden()
    assert all(field.accessibleName() for field in (panel.twitch, panel.youtube, panel.prefixes))
    panel.configure.click()
    panel.twitch.setText("Streamer")
    panel.save.click()
    assert panel.toggle.isEnabled()
    panel.toggle.click()
    assert focus_mode.load().enabled
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    receive = ctrl._make_handler(queue)
    receive(message("Alice", "global"))
    receive(message("Bob", "@Streamer hello"))
    assert [row.user for row in ctrl.pending_messages] == ["Bob"]
    panel.set_platform("youtube")
    assert not panel.toggle.isEnabled()
    panel.set_platform("twitch")
    assert panel.toggle.isChecked()
