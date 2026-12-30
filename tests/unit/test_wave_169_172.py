"""Cross-feature checks on the exact four published candidate trees."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from stream_session import SILERO_VOICE, Session, wait_for
from test_author_announcements import send

from lindoma.chat.listeners import ChatMessage
from lindoma.core import focus_mode, stress
from lindoma.core.message_filters import FilterSettings, load_filter_settings, save_filter_settings
from lindoma.core.message_queue import PauseClock, QueueItem
from lindoma.core.queue_settings import QueueSettings, load_queue_settings, save_queue_settings
from lindoma.core.runtime import SimpleModeController
from lindoma.user_paths import current

if TYPE_CHECKING:
    from collections.abc import Callable

FOCUS = focus_mode.FocusSettings(
    enabled=True, twitch_aliases=("streamer",), youtube_aliases=("streamer",), prefixes=("вопрос",)
)


def _controller() -> SimpleModeController:
    ctl = SimpleModeController(engines={}, filter_settings=FilterSettings(cooldown_seconds=0))
    ctl._queue_settings = QueueSettings(group_duplicates=True)
    return ctl


def _chat(user: str, text: str) -> ChatMessage:
    return ChatMessage(user, text, datetime.now(UTC), "twitch")


def test_focus_changes_do_not_group_with_leaders_from_prior_policy() -> None:
    ctl = _controller()
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    handler = ctl._make_handler(queue)
    off = replace(FOCUS, enabled=False)
    ctl.set_focus(off)
    handler(_chat("first", "@streamer hello"))
    ctl.set_focus(FOCUS)
    handler(_chat("second", "@streamer hello"))
    ctl.set_focus(off)
    handler(_chat("third", "@streamer hello"))
    handler(_chat("fourth", "@streamer hello"))
    assert [m.user for m in ctl.pending_messages] == ["first", "second", "third"]
    assert [m.group_count for m in ctl.pending_messages] == [1, 1, 2]
    assert ctl.drop_counts == {"duplicate_grouped": 1}


def test_deferred_intake_uses_its_own_policy_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    ctl = _controller()
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    callbacks: list[tuple[Callable[..., None], tuple[object, ...]]] = []

    def schedule(callback: Callable[..., None], *args: object) -> bool:
        callbacks.append((callback, args))
        return True

    monkeypatch.setattr(ctl, "_call_in_loop", schedule)
    handler = ctl._make_handler(queue)
    ctl.set_focus(replace(FOCUS, enabled=False))
    handler(_chat("first", "@streamer hello"))
    handler(_chat("old", "unaddressed while off"))
    ctl.set_focus(FOCUS)
    handler(_chat("second", "@streamer hello"))
    handler(_chat("new", "unaddressed while on"))
    for callback, args in callbacks:
        callback(*args)
    assert [m.user for m in ctl.pending_messages] == ["first", "old", "second"]
    assert [m.group_count for m in ctl.pending_messages] == [1, 1, 1]
    assert ctl.drop_counts == {"focus_filtered": 1}


def test_focus_toggle_keeps_the_newest_age_and_count_of_an_old_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stamp = [100.0]

    def now(_clock: PauseClock) -> float:
        return stamp[0]

    monkeypatch.setattr(PauseClock, "now", now)
    ctl = _controller()
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    handler = ctl._make_handler(queue)
    ctl.set_focus(replace(FOCUS, enabled=False))
    handler(_chat("first", "@streamer hello"))
    stamp[0] = 102.0
    handler(_chat("second", "@streamer hello"))
    ctl.set_focus(FOCUS)
    first = queue.get_nowait()
    assert first is not None
    assert ctl.pending_messages[0].group_count == 2
    assert ctl._messages.take_received_at(first) == 102.0


def _configure_wave(*, names: bool = True, cooldown: float = 0.0, limit: int = 500) -> None:
    stress.save_dictionary({"raid": "рэйд", "замок": "з+амок"})
    focus_mode.save(FOCUS)
    save_queue_settings(QueueSettings(group_duplicates=True))
    save_filter_settings(
        FilterSettings(
            announce_author=names,
            cooldown_seconds=cooldown,
            stream_text_limit=limit,
            swear_words=["маяк"],
        )
    )


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
def test_all_four_features_keep_approved_text_and_apply_only_allowed_speech(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
) -> None:
    _configure_wave(limit=18)
    raw = "вопрос: raid 42"
    late = "Скоро raid 42 всем @streamer"
    with Session(
        monkeypatch, voice=SILERO_VOICE, platform=platform, settings=load_filter_settings()
    ) as session:
        send(session, "ignored", "обычный raid")
        send(session, "blocked", "вопрос: маяк")
        send(session, "link", "https://example.test/(@streamer)")
        send(session, "замок", raw)
        send(session, "замок", raw)
        send(session, "raid", raw)
        send(session, "Ира", late)
        assert wait_for(lambda: session.controller.played == 4)
    assert session.speakers.finished == [
        "з+амок: вопрос: рэйд сорок два",
        "вопрос: рэйд сорок два",
        "рэйд: вопрос: рэйд сорок два",
        "Ира: Скоро рэйд сорок два всем",
    ]
    assert [row.message.message for row in session.controller.spoken_history] == [
        raw,
        raw,
        raw,
        "Скоро raid 42 всем",
    ]
    assert session.controller.drop_counts == {"focus_filtered": 1, "blocked_word": 1, "link": 1}
    assert load_filter_settings().announce_author
    assert load_queue_settings().group_duplicates
    assert focus_mode.load() == FOCUS
    assert stress.load_dictionary() == {"raid": "рэйд", "замок": "з+амок"}


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
def test_focus_cooldown_and_grouping_share_one_admission_decision(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
) -> None:
    _configure_wave(names=False, cooldown=20)
    with Session(
        monkeypatch, voice=SILERO_VOICE, platform=platform, settings=load_filter_settings()
    ) as session:
        session.speakers.hold()
        send(session, "start", "вопрос: начало")
        assert wait_for(lambda: session.speakers.started)
        send(session, "alice", "привет")
        send(session, "alice", "вопрос: raid")
        send(session, "alice", "вопрос: raid")
        send(session, "bob", "вопрос: raid")
        send(session, "carol", "вопрос: другое")
        send(session, "dean", "вопрос: raid")
        assert wait_for(lambda: session.controller.drop_counts.get("duplicate_grouped") == 2)
        assert [m.group_count for m in session.controller.pending_messages] == [1, 3, 1]
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 3)
    assert session.speakers.finished == ["вопрос: начало", "вопрос: рэйд", "вопрос: другое"]
    assert session.controller.drop_counts == {
        "focus_filtered": 1,
        "cooldown": 1,
        "duplicate_grouped": 2,
    }


def test_skip_late_error_is_recomputed_with_shared_pronunciation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_wave()
    with Session(monkeypatch, voice=SILERO_VOICE, settings=load_filter_settings()) as session:
        session.speakers.hold()
        session.engine.errors["вопрос: рэйд два"] = RuntimeError("synthetic stale synthesis")
        send(session, "Ира", "вопрос: raid 1")
        assert wait_for(lambda: session.speakers.started == ["Ира: вопрос: рэйд один"])
        send(session, "Ира", "вопрос: raid 2")
        assert wait_for(
            lambda: session.engine.spoken == ["Ира: вопрос: рэйд один", "вопрос: рэйд два"]
        )
        active = session.controller.active_message_id
        assert active is not None
        assert session.controller.skip(active)
        assert wait_for(lambda: "Ира: вопрос: рэйд два" in session.speakers.started)
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == ["Ира: вопрос: рэйд два"]
    assert session.controller.drop_counts == {"skipped": 1}
    assert [row.message.message for row in session.controller.spoken_history] == ["вопрос: raid 2"]


def test_pronunciation_that_forms_blocked_text_cannot_resurrect_a_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_wave()
    stress.save_dictionary({"raid": "маяк"})
    with Session(monkeypatch, voice=SILERO_VOICE, settings=load_filter_settings()) as session:
        send(session, "raid", "вопрос: привет")
        send(session, "Ира", "вопрос: raid")
        send(session, "Ира", "вопрос: мир")
        assert wait_for(lambda: session.controller.played == 2)
    assert session.speakers.finished == ["вопрос: привет", "Ира: вопрос: мир"]
    assert session.controller.drop_counts == {"blocked_word": 1}


def test_legacy_profile_does_not_opt_in_to_any_of_the_four_features(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"filters": {"cooldown_seconds": 0}, "queue": {"size": 20}}', encoding="utf-8")
    before = path.read_bytes()
    with Session(monkeypatch, voice=SILERO_VOICE, settings=load_filter_settings()) as session:
        send(session, "first", "привет raid")
        send(session, "second", "привет raid")
        assert wait_for(lambda: session.controller.played == 2)
    assert session.speakers.finished == ["привет raid", "привет raid"]
    assert not session.controller.drop_counts
    assert path.read_bytes() == before


def test_cross_feature_diagnostics_have_reasons_without_hidden_text_or_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lindoma.core import logger
    from lindoma.core.diagnostics import export_diagnostics
    from lindoma.core.settings_store import update_settings

    _configure_wave()
    paths = current()
    update_settings(paths.settings_file, lambda data: data.update({"log_full_text": True}))
    monkeypatch.setenv("LINDOMA_LOG_LEVEL", "debug")
    logger.reset_logging()
    source = logger.configure_logging(paths)
    try:
        with Session(monkeypatch, settings=load_filter_settings()) as session:
            send(session, "HiddenSyntheticViewer", "unique hidden synthetic chat")
            send(session, "NamedSyntheticViewer", "вопрос: hello")
            assert wait_for(lambda: session.controller.played == 1)
        assert session.speakers.finished == ["NamedSyntheticViewer: вопрос: hello"]
        _grouped_arrivals(monkeypatch)
        dest = source.with_name("share.jsonl")
        export_diagnostics(source, dest)
        exported = dest.read_text(encoding="utf-8")
        assert "focus_filtered" in exported
        assert "duplicate_grouped" in exported
        for data in (source.read_text(encoding="utf-8"), exported):
            assert "SyntheticViewer" not in data
            assert "unique hidden synthetic chat" not in data
        assert "вопрос: hello" not in exported
        assert "вопрос: repeat" not in exported
    finally:
        logger.reset_logging()


def _grouped_arrivals(monkeypatch: pytest.MonkeyPatch) -> None:
    save_filter_settings(replace(load_filter_settings(), announce_author=False))
    with Session(monkeypatch, settings=load_filter_settings()) as session:
        session.speakers.hold()
        send(session, "StartSyntheticViewer", "вопрос: hold")
        assert wait_for(lambda: session.speakers.started)
        send(session, "FirstSyntheticViewer", "вопрос: repeat")
        send(session, "JoinedSyntheticViewer", "вопрос: repeat")
        assert wait_for(lambda: session.controller.drop_counts.get("duplicate_grouped") == 1)
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 2)
