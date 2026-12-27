"""Clearing the live queue accounts for each removed waiting message."""

from __future__ import annotations

from unittest.mock import Mock

import pytest
from stream_session import Session, wait_for

from lindoma.core.language import use_language
from lindoma.core.queue_settings import QueueSettings, save_queue_settings


def test_clear_counts_waiting_ids_and_keeps_current(monkeypatch: pytest.MonkeyPatch) -> None:
    save_queue_settings(QueueSettings(size=2))
    session = Session(monkeypatch)
    session.speakers.hold()
    logger = Mock()
    session.controller._log = logger
    with session:
        session.push("one")
        assert wait_for(lambda: session.speakers.started == ["one"])
        session.push("two", "three")
        assert wait_for(lambda: len(session.controller.pending_messages) == 3)
        current, *waiting = session.controller.pending_messages
        assert current.message_id == session.controller.active_message_id

        session.controller.clear()
        assert wait_for(lambda: not session.controller.pending_messages)
        session.controller.clear()
        session.speakers.free.set()
        session.push("four")
        assert wait_for(lambda: session.speakers.finished == ["one", "four"])
        assert session.controller.drop_counts == {"cleared": 2}

        calls = logger.message_dropped.call_args_list
        assert [call.kwargs["reason"] for call in calls] == ["cleared", "cleared"]
        assert [call.kwargs["message_id"] for call in calls] == [
            item.message_id for item in waiting
        ]


def test_clear_counts_message_held_by_paused_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session(monkeypatch)
    with session:
        session.controller.pause()
        session.push("one", "two")
        assert wait_for(lambda: len(session.controller.pending_messages) == 2)
        queue = session.controller._queue
        assert queue is not None
        assert wait_for(lambda: queue.qsize() == 1)
        session.controller.clear()
        assert wait_for(lambda: not session.controller.pending_messages)
        session.controller.clear()
        session.controller.resume()
        session.push("three")
        assert wait_for(lambda: session.speakers.finished == ["three"])
        assert session.controller.drop_counts == {"cleared": 2}


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("ru", "Не озвучено: 2 (очищены вручную: 2)"),
        ("en", "Not spoken: 2 (cleared by hand: 2)"),
    ],
)
def test_clear_reason_has_a_localized_summary(language: str, expected: str) -> None:
    from lindoma.ui.queue_panel import _drops_text

    use_language(language)
    assert _drops_text({"cleared": 2}, 2) == expected
