"""Freshness follows the last joined message, not the queue position of the first."""

from __future__ import annotations

from datetime import UTC, datetime
from threading import Event

import pytest
from stream_session import Session, wait_for

from lindoma.chat.listeners import ChatMessage
from lindoma.core.message_filters import FilterSettings
from lindoma.core.message_queue import PauseClock
from lindoma.core.queue_settings import QueueSettings, save_queue_settings


def send(session: Session, user: str, text: str) -> None:
    handler = session.chat.events.on_message
    assert handler is not None
    handler(ChatMessage(user, text, datetime.now(UTC), "twitch"))


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    values = [100.0]

    def now(_self: PauseClock) -> float:
        return values[0]

    monkeypatch.setattr(PauseClock, "now", now)
    return values


@pytest.mark.parametrize(("turn", "spoken"), [(103.0, True), (106.0, False)])
def test_join_keeps_queue_position_and_ages_from_newest(
    monkeypatch: pytest.MonkeyPatch, clock: list[float], turn: float, *, spoken: bool
) -> None:
    save_queue_settings(QueueSettings(group_duplicates=True, prepare_ahead=False))
    settings = FilterSettings(cooldown_seconds=0.0, max_message_age_s=2.5)
    with Session(monkeypatch, settings=settings) as session:
        session.speakers.hold()
        session.push("hold")
        assert wait_for(lambda: session.speakers.started == ["hold"])
        send(session, "alice", "hello")
        assert wait_for(
            lambda: any(m.message == "hello" for m in session.controller.pending_messages)
        )
        clock[0] = 102.0
        send(session, "bob", "different")
        send(session, "carol", "hello")
        assert wait_for(lambda: session.controller.drop_counts.get("duplicate_grouped") == 1)
        clock[0] = 102.8
        send(session, "dean", "hello")
        assert wait_for(lambda: session.controller.drop_counts.get("duplicate_grouped") == 2)
        clock[0] = turn
        session.speakers.free.set()
        assert wait_for(lambda: not session.controller.pending_messages)
    assert session.speakers.finished == (["hold", "hello", "different"] if spoken else ["hold"])
    assert session.controller.drop_counts == (
        {"duplicate_grouped": 2} if spoken else {"duplicate_grouped": 2, "stale": 2}
    )


def test_deduplication_does_not_age_messages_while_the_voice_loads(
    monkeypatch: pytest.MonkeyPatch,
    clock: list[float],
) -> None:
    save_queue_settings(QueueSettings(group_duplicates=True))
    settings = FilterSettings(cooldown_seconds=0.0, max_message_age_s=2.0)
    session = Session(monkeypatch, settings=settings)
    loaded = Event()

    def load(_voice_id: str) -> None:
        loaded.wait(5)

    monkeypatch.setattr(session.engine, "ensure_voice", load)
    with session:
        try:
            send(session, "alice", "hello")
            assert wait_for(lambda: session.controller.pending_messages)
            clock[0] += 2.5
            send(session, "bob", "hello")
            assert wait_for(lambda: session.controller.drop_counts.get("duplicate_grouped") == 1)
        finally:
            loaded.set()
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == ["hello"]
