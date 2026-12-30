"""Only waiting, already-approved identical messages may group."""

from __future__ import annotations

import asyncio
import json
import time
from threading import Event
from types import SimpleNamespace

import pytest
from stream_session import Session, wait_for

from lindoma.chat.listeners import TwitchListener, YouTubeListener
from lindoma.chat.youtube_text import YouTubeItem
from lindoma.core.message_filters import FilterSettings
from lindoma.core.message_queue import PauseClock, PendingMessage, PendingMessages, QueueItem
from lindoma.core.queue_settings import QueueSettings, load_queue_settings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.settings_store import update_settings
from lindoma.user_paths import current


def _configure(*, enabled: bool = True, size: int = 100) -> None:
    update_settings(
        current().settings_file,
        lambda data: data.update(
            {
                "queue": {
                    "group_duplicates": enabled,
                    "group_window_s": 3,
                    "size": size,
                    "prepare_ahead": False,
                },
            }
        ),
    )


def send(session: Session, user: str, text: str) -> None:
    if session.platform == "twitch":
        twitch = TwitchListener()
        twitch._connected = True
        twitch.set_event_listener(session.chat.events)
        twitch._receive(SimpleNamespace(text=text, chatter=SimpleNamespace(display_name=user)))
    else:
        youtube = YouTubeListener()
        youtube.set_event_listener(session.chat.events)
        youtube._dispatch(YouTubeItem("synthetic-id", user, text))


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
def test_group_retains_first_fifo_position_and_one_history_entry(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
) -> None:
    _configure()
    with Session(monkeypatch, platform=platform) as session:
        session.speakers.hold()
        send(session, "starter", "hold")
        assert wait_for(lambda: session.speakers.started == ["hold"])
        send(session, "alice", "hello")
        send(session, "bob", "different")
        send(session, "carol", "hello")
        assert wait_for(lambda: session.controller.drop_counts.get("duplicate_grouped") == 1)
        assert [m.message for m in session.controller.pending_messages] == [
            "hold",
            "hello",
            "different",
        ]
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 3)
    assert session.speakers.finished == ["hold", "hello", "different"]
    assert [row.message.message for row in session.controller.spoken_history] == [
        "hold",
        "hello",
        "different",
    ]
    assert session.controller.drop_counts == {"duplicate_grouped": 1}


def test_group_refreshes_ttl_from_latest_arrival(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stamp = [100.0]

    def clock_now(_self: PauseClock) -> float:
        return stamp[0]

    monkeypatch.setattr(PauseClock, "now", clock_now)
    _configure()
    settings = FilterSettings(cooldown_seconds=0.0, max_message_age_s=2.5)
    with Session(monkeypatch, settings=settings) as session:
        session.speakers.hold()
        send(session, "starter", "hold")
        assert wait_for(lambda: session.speakers.started == ["hold"])
        send(session, "alice", "hello")
        assert wait_for(
            lambda: any(m.message == "hello" for m in session.controller.pending_messages)
        )
        stamp[0] = 102.0
        send(session, "bob", "hello")
        assert wait_for(lambda: session.controller.drop_counts.get("duplicate_grouped") == 1)
        stamp[0] = 103.0
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 2)
    assert session.speakers.finished == ["hold", "hello"]


def test_join_does_not_evict_oldest_at_capacity(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure(size=2)
    with Session(monkeypatch) as session:
        session.speakers.hold()
        send(session, "starter", "hold")
        assert wait_for(lambda: session.speakers.started == ["hold"])
        send(session, "alice", "hello")
        send(session, "bob", "different")
        send(session, "carol", "hello")
        assert wait_for(lambda: session.controller.drop_counts.get("duplicate_grouped") == 1)
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 3)
    assert session.speakers.finished == ["hold", "hello", "different"]
    assert session.controller.drop_counts == {"duplicate_grouped": 1}


def test_old_profile_keeps_identical_messages_separate_without_a_write() -> None:
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"queue": {"size": 20}}', encoding="utf-8")
    before = path.read_bytes()
    settings = load_queue_settings()
    assert not settings.group_duplicates
    assert settings.group_window_s == 3
    assert path.read_bytes() == before
    controller = SimpleModeController(engines={})
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    handler = controller._make_handler(queue)
    from datetime import UTC, datetime

    from lindoma.chat.listeners import ChatMessage

    for user in ("alice", "bob"):
        handler(ChatMessage(user, "hello", datetime.now(UTC), "twitch"))
    assert [m.group_count for m in controller.pending_messages] == [1, 1]
    assert not controller.drop_counts
    assert path.read_bytes() == before


def test_window_is_from_first_arrival_and_dequeue_closes_group() -> None:
    messages = PendingMessages()
    first = PendingMessage("alice", "same", message_id="first")
    messages.add(first, group_at=10.0, received_at=100.0)
    second = PendingMessage("bob", "same", message_id="second")
    assert messages.join_group(second, 13.0, 100.5, 3, 0)
    third = PendingMessage("carol", "same", message_id="third")
    assert not messages.join_group(third, 13.001, 101.0, 3, 0)
    assert not messages.join_group(second, 12.0, 101.0, 3, 0)
    assert messages.take_received_at(QueueItem("alice", "same", "first", 100.0)) == 100.5
    assert not messages.join_group(third, 12.5, 101.0, 3, 0)
    assert messages.snapshot()[0].group_count == 2


def test_dequeued_but_paused_item_is_not_joinable(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure()
    with Session(monkeypatch) as session:
        controller = session.controller
        controller.pause()
        send(session, "alice", "hello")

        def worker_holds_first() -> bool:
            queue = controller._queue
            return queue is not None and not queue.qsize() and bool(controller.pending_messages)

        assert wait_for(worker_holds_first)
        send(session, "bob", "hello")
        send(session, "carol", "hello")
        assert wait_for(lambda: controller.drop_counts.get("duplicate_grouped") == 1)
        assert [m.group_count for m in controller.pending_messages] == [1, 2]
        controller.resume()
        assert wait_for(lambda: controller.played == 2)
    assert session.speakers.finished == ["hello", "hello"]


def test_voice_loading_does_not_spend_group_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    stamp = [100.0]

    def clock_now(_self: PauseClock) -> float:
        return stamp[0]

    monkeypatch.setattr(PauseClock, "now", clock_now)
    _configure()
    settings = FilterSettings(cooldown_seconds=0.0, max_message_age_s=1.0)
    session = Session(monkeypatch, settings=settings)
    loaded = Event()

    def load(_voice: str) -> None:
        loaded.wait(5)

    monkeypatch.setattr(session.engine, "ensure_voice", load)
    with session:
        try:
            send(session, "alice", "hello")
            assert wait_for(lambda: session.controller.pending_messages)
            stamp[0] = 110.0
            send(session, "bob", "hello")
            assert wait_for(lambda: session.controller.drop_counts.get("duplicate_grouped") == 1)
            stamp[0] = 120.0
        finally:
            loaded.set()
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == ["hello"]


def test_groups_respect_replacements_prefixes_numeric_values_and_cooldowns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure()
    settings = FilterSettings(
        cooldown_seconds=20.0,
        stream_text_limit=5,
        swear_words=["marker", "other"],
        swear_mode="replace",
        swear_replacement="safe",
    )
    with Session(monkeypatch, settings=settings) as session:
        session.speakers.hold()
        send(session, "start", "hold")
        assert wait_for(lambda: session.speakers.started == ["hold"])
        for user, text in [
            ("a", "marker"),
            ("b", "other"),
            ("c", "hello X"),
            ("d", "hello Y"),
            ("e", "42"),
            ("f", "43"),
            ("g", "same"),
            ("h", "same"),
            ("h", "same"),
        ]:
            send(session, user, text)
        assert wait_for(lambda: session.controller.drop_counts.get("cooldown") == 1)
        assert wait_for(lambda: session.controller.drop_counts.get("duplicate_grouped") == 1)
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 8)
    assert session.speakers.finished == [
        "hold",
        "safe",
        "safe",
        "hello",
        "hello",
        "42",
        "43",
        "same",
    ]
    assert session.controller.drop_counts == {"cooldown": 1, "duplicate_grouped": 1}


def test_clear_skip_and_active_arrivals_do_not_keep_an_old_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure()
    with Session(monkeypatch) as session:
        ctl = session.controller
        session.speakers.hold()
        send(session, "a", "hello")
        assert wait_for(lambda: ctl.active_message_id)
        send(session, "b", "hello")
        send(session, "c", "hello")
        assert wait_for(lambda: ctl.drop_counts.get("duplicate_grouped") == 1)
        waiting = [m for m in ctl.pending_messages if m.message_id != ctl.active_message_id]
        assert len(waiting) == 1
        ctl.clear()
        assert wait_for(lambda: ctl.drop_counts.get("cleared") == 1)
        send(session, "d", "hello")
        assert wait_for(lambda: any(m.user == "d" for m in ctl.pending_messages))
        ctl.clear()
        assert wait_for(lambda: ctl.drop_counts.get("cleared") == 2)
        send(session, "e", "hello")
        assert wait_for(lambda: any(m.user == "e" for m in ctl.pending_messages))
        active = ctl.active_message_id
        assert active is not None
        assert ctl.skip(active)
        session.speakers.free.set()
        assert wait_for(lambda: ctl.played == 1)
    assert session.speakers.finished == ["hello"]
    assert session.controller.drop_counts == {"duplicate_grouped": 1, "skipped": 1, "cleared": 2}


def test_dense_groups_are_bounded_and_distinct_messages_use_original_capacity() -> None:
    from datetime import UTC, datetime

    from lindoma.chat.listeners import ChatMessage

    for repeated in (True, False):
        ctl = SimpleModeController(engines={}, filter_settings=FilterSettings(cooldown_seconds=0))
        ctl._queue_settings = QueueSettings(group_duplicates=True, size=500)
        queue: asyncio.Queue[QueueItem | None] = asyncio.Queue(maxsize=500)
        handler = ctl._make_handler(queue)
        for index in range(1000):
            text = "hello" if repeated else f"message {index}"
            handler(ChatMessage(f"viewer-{index}", text, datetime.now(UTC), "twitch"))
        if repeated:
            assert queue.qsize() == 8
            assert sum(m.group_count for m in ctl.pending_messages) == 1000
            assert ctl.drop_counts == {"duplicate_grouped": 992}
        else:
            assert queue.qsize() == 500
            assert ctl.drop_counts == {"queue_full": 500}
            assert ctl.pending_messages[0].message == "message 500"


@pytest.mark.parametrize("language", ["ru", "en"])
def test_group_settings_are_visible_in_both_languages(language: str) -> None:
    pytest.importorskip("PyQt6.QtWidgets")
    from lindoma.core.language import use_language
    from lindoma.ui.performance_section import PerformanceSection

    use_language(language)
    section = PerformanceSection()
    section.show()
    try:
        assert section.group_duplicates.isVisible()
        assert section.group_duplicates.text() == (
            "Объединять одинаковые сообщения" if language == "ru" else "Group identical messages"
        )
        assert not section.group_duplicates.isChecked()
        assert section.group_window.value() == 3
        assert not section.group_window.isEnabled()
        section.group_duplicates.click()
        assert section.group_window.isEnabled()
        section.group_window.setValue(5)
        section.save_button.click()
        saved = load_queue_settings()
        assert saved.group_duplicates
        assert saved.group_window_s == 5
    finally:
        section.close()


@pytest.mark.parametrize("language", ["ru", "en"])
def test_queue_card_updates_group_count(language: str) -> None:
    pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtWidgets import QApplication, QLabel

    from lindoma.core.language import use_language
    from lindoma.ui.queue_panel import QueuePanel, _drops_text

    use_language(language)
    ctl = SimpleModeController(engines={})
    ctl._queue_settings = QueueSettings(group_duplicates=True)
    panel = QueuePanel(None, ctl)
    panel.show()
    try:
        queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
        ctl._enqueue(queue, "alice", "same", group_at=10.0)
        panel._sync_from_controller()
        ctl._enqueue(queue, "bob", "same", group_at=11.0)
        panel._sync_from_controller()
        QApplication.processEvents()
        badge = panel.findChild(QLabel, "queueGroupCount")
        assert badge is not None
        assert badge.text() == "×2"
        assert ("объединены" if language == "ru" else "grouped duplicates") in _drops_text(
            {"duplicate_grouped": 1},
            2,
        )
    finally:
        panel.close()


def test_grouped_reason_is_exported_without_viewer_or_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lindoma.core import logger
    from lindoma.core.diagnostics import export_diagnostics

    paths = current()
    paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
    paths.settings_file.write_text('{"log_full_text": true}', encoding="utf-8")
    monkeypatch.setenv("LINDOMA_LOG_LEVEL", "debug")
    logger.reset_logging()
    source = logger.configure_logging(paths)
    try:
        ctl = SimpleModeController(engines={})
        ctl._queue_settings = QueueSettings(group_duplicates=True)
        queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
        ctl._enqueue(queue, "synthetic-first", "private synthetic text", group_at=10)
        ctl._enqueue(queue, "synthetic-second", "private synthetic text", group_at=11)
        rows = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines()]
        dropped = [row for row in rows if row.get("reason") == "duplicate_grouped"]
        assert len(dropped) == 1
        assert "private synthetic text" not in json.dumps(dropped)
        assert "synthetic-second" not in json.dumps(dropped)
        destination = source.with_name("share.jsonl")
        export_diagnostics(source, destination)
        exported = destination.read_text(encoding="utf-8")
        assert "duplicate_grouped" in exported
        assert "private synthetic text" not in exported
        assert "synthetic-second" not in exported
    finally:
        logger.reset_logging()


def test_removed_leader_and_expired_group_cannot_capture_a_later_arrival() -> None:
    messages = PendingMessages()
    first = PendingMessage("alice", "same", message_id="first")
    messages.add(first, group_at=10.0, received_at=100.0)
    messages.voice_ready(100.0)
    second = PendingMessage("bob", "same", message_id="second")
    assert not messages.join_group(second, 11.0, 102.0, 3, 1)
    assert messages.remove_waiting("first")
    assert not messages.join_group(second, 11.0, 100.5, 3, 2)
    messages.add(second, group_at=11.0, received_at=100.5)
    assert messages.snapshot() == [second]


def test_pause_does_not_spend_waiting_group_age(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure()
    settings = FilterSettings(cooldown_seconds=0.0, max_message_age_s=0.5)
    with Session(monkeypatch, settings=settings) as session:
        session.controller.pause()
        send(session, "starter", "first")
        assert wait_for(lambda: session.controller.pending_messages)
        send(session, "alice", "second")
        send(session, "bob", "second")
        assert wait_for(lambda: session.controller.drop_counts.get("duplicate_grouped") == 1)
        time.sleep(0.65)
        session.controller.resume()
        assert wait_for(lambda: session.controller.played == 2)
    assert session.speakers.finished == ["first", "second"]
    assert session.controller.drop_counts == {"duplicate_grouped": 1}


def test_stop_does_not_count_unsounded_group_leader(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure()
    with Session(monkeypatch) as session:
        session.speakers.hold()
        send(session, "a", "hold")
        assert wait_for(lambda: session.controller.active_message_id)
        send(session, "b", "waiting")
        send(session, "c", "waiting")
        assert wait_for(lambda: session.controller.drop_counts.get("duplicate_grouped") == 1)
    assert session.controller.drop_counts == {"duplicate_grouped": 1}
    assert session.controller.played == 0
    assert session.controller.pending_messages == []


@pytest.mark.parametrize("window", [True, 1, 6, "3", None])
def test_bad_window_uses_default(window: object) -> None:
    update_settings(
        current().settings_file,
        lambda data: data.update(
            {
                "queue": {"group_duplicates": True, "group_window_s": window},
            }
        ),
    )
    assert load_queue_settings().group_window_s == 3
