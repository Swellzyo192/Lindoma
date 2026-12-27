"""The history keeps only what was played to the end."""

from __future__ import annotations

from typing import TYPE_CHECKING

from stream_session import Session, wait_for

from lindoma.core.message_queue import HISTORY_SIZE, PendingMessage, SpokenHistory

if TYPE_CHECKING:
    import pytest


def test_only_messages_played_to_the_end_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session(monkeypatch)
    session.engine.errors["broken"] = ValueError("fake")
    with session:
        session.speakers.hold()
        session.push("skipped", "broken", "heard")
        assert wait_for(lambda: session.speakers.started == ["skipped"])
        active = session.controller.inflight_message
        assert active is not None
        session.controller.skip(active.message_id)
        assert wait_for(lambda: session.speakers.started == ["skipped", "heard"])
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 1)
    history = session.controller.spoken_history
    assert [spoken.message.message for spoken in history] == ["heard"]
    session.controller.clear_spoken_history()
    assert session.controller.spoken_history == []


def test_history_is_bounded_and_its_snapshot_is_a_copy() -> None:
    history = SpokenHistory()
    for number in range(HISTORY_SIZE + 1):
        history.add(PendingMessage("viewer", str(number)))
    history.snapshot().clear()
    texts = [spoken.message.message for spoken in history.snapshot()]
    assert texts == [str(number) for number in range(1, HISTORY_SIZE + 1)]
