"""Skip drops exactly the message being spoken; every test uses the real playback loop."""

from __future__ import annotations

import time

import pytest
from stream_session import Session, wait_for

from lindoma.tts.silero_text import SileroInputError


def active_id(session: Session) -> str:
    message = session.controller.inflight_message
    assert message is not None
    return message.message_id


@pytest.fixture
def playing(monkeypatch: pytest.MonkeyPatch) -> Session:
    """Create a session whose clips play until they are released or skipped."""
    session = Session(monkeypatch)
    session.speakers.hold()
    return session


def test_skip_during_playback_starts_the_prepared_message_at_once(playing: Session) -> None:
    with playing as session:
        session.push("one", "two", "three")
        assert wait_for(lambda: session.engine.spoken == ["one", "two"])
        assert session.controller.active_message_id
        assert session.controller.skip(active_id(session))
        skipped_at = time.monotonic()
        assert wait_for(lambda: session.speakers.started == ["one", "two"])
        assert time.monotonic() - skipped_at < 0.2
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 2)
    assert session.speakers.finished == ["two", "three"]
    assert session.controller._dropped_by_reason == {"skipped": 1}
    assert session.engine.spoken == ["one", "two", "three"]
    assert not [text for text, kind in session.statuses if kind == "error"]


def test_skip_during_synthesis_drops_only_that_message(monkeypatch: pytest.MonkeyPatch) -> None:
    with Session(monkeypatch) as session:
        session.engine.hold()
        session.push("one", "two")
        assert wait_for(lambda: session.engine.spoken == ["one"])
        assert session.controller.skip(active_id(session))
        session.engine.free.set()
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.started == ["two"]


@pytest.mark.parametrize("error", [RuntimeError(), SileroInputError("unreadable")])
def test_skipped_message_that_fails_counts_only_as_skipped(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    with Session(monkeypatch) as session:
        session.engine.errors["one"] = error
        session.engine.hold()
        session.push("one", "two")
        assert wait_for(lambda: session.engine.spoken == ["one"])
        assert session.controller.skip(active_id(session))
        session.engine.free.set()
        assert wait_for(lambda: session.controller.played == 1)
        assert session.controller.drop_counts == {"skipped": 1}
    assert not [text for text, kind in session.statuses if kind == "error"]


def test_second_click_on_the_same_message_does_nothing(playing: Session) -> None:
    with playing as session:
        session.push("one", "two")
        assert wait_for(lambda: session.speakers.started == ["one"])
        first = active_id(session)
        assert session.controller.skip(first)
        assert not session.controller.skip(first)
        assert wait_for(lambda: session.speakers.started == ["one", "two"])
        assert not session.controller.skip(first)
        session.speakers.free.set()
        assert wait_for(lambda: session.speakers.finished == ["two"])


def test_skip_with_nothing_active_never_eats_a_future_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with Session(monkeypatch) as session:
        assert not session.controller.skip("")
        session.push("one")
        assert wait_for(lambda: session.controller.played == 1)


def test_skip_leaves_a_waiting_message_in_the_queue(playing: Session) -> None:
    with playing as session:
        session.push("one", "two")
        assert wait_for(lambda: len(session.controller.pending_messages) == 2)
        waiting = session.controller.pending_messages[-1].message_id
        assert not session.controller.skip(waiting)
        session.speakers.free.set()
        assert wait_for(lambda: session.speakers.finished == ["one", "two"])


def test_skip_then_stop_ends_the_session(playing: Session) -> None:
    with playing as session:
        session.push("one", "two")
        assert wait_for(lambda: session.speakers.started == ["one"])
        session.controller.skip(active_id(session))
        started = time.monotonic()
        session.controller.stop()
        assert time.monotonic() - started < 1
        assert not session.controller.running
    assert session.speakers.finished == []


def test_stop_interrupts_the_clip_and_is_not_a_skip(playing: Session) -> None:
    with playing as session:
        session.push("one")
        assert wait_for(lambda: session.speakers.started == ["one"])
        started = time.monotonic()
        session.controller.stop()
        assert time.monotonic() - started < 1
    assert session.speakers.finished == []
    assert session.controller._dropped_by_reason == {}


def test_skip_and_clear_leave_nothing_to_play(playing: Session) -> None:
    with playing as session:
        session.push("one", "two")
        assert wait_for(lambda: session.engine.spoken == ["one", "two"])
        session.controller.clear()
        assert wait_for(lambda: not session.controller.pending_messages)
        assert session.controller.skip(active_id(session))
        assert wait_for(lambda: session.controller.inflight_message is None)
        session.speakers.free.set()
        session.push("three")
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == ["three"]


def test_skip_during_a_pause_drops_the_current_message_and_keeps_the_pause(
    playing: Session,
) -> None:
    with playing as session:
        session.push("one", "two")
        assert wait_for(lambda: session.speakers.started == ["one"])
        session.controller.pause()
        assert session.controller.skip(active_id(session))
        assert wait_for(lambda: session.controller.inflight_message is None)
        held = session.controller.pending_messages[0].message_id
        assert not session.controller.skip(held)
        time.sleep(0.15)
        assert session.speakers.started == ["one"]
        assert session.statuses[-1][1] == "paused"
        session.speakers.free.set()
        session.controller.resume()
        assert wait_for(lambda: session.speakers.finished == ["two"])


def test_the_time_from_message_to_sound_leaves_out_the_pause(playing: Session) -> None:
    with playing as session:
        assert session.controller.sound_delay_s is None
        session.controller.pause()
        session.push("one")
        assert wait_for(lambda: session.controller.pending_messages)
        time.sleep(0.5)
        session.controller.resume()
        assert wait_for(lambda: session.controller.sound_delay_s is not None)
        assert session.controller.sound_delay_s is not None
        assert 0 < session.controller.sound_delay_s < 0.4


def test_counters_start_again_with_the_session(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session(monkeypatch)
    session.engine.errors["bad"] = RuntimeError("no model")
    with session:
        session.push("!!!", "bad", "good")
        assert wait_for(lambda: session.controller.played == 1)
        assert session.controller.drop_counts == {"no_alphanumeric": 1, "failed": 1}
    session.chat.connected.clear()
    with session:
        assert session.controller.drop_counts == {}
        assert session.controller.sound_delay_s is None
