"""The end of a broadcast: what is queued is spoken, unless the session has to stop."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from stream_session import Session, wait_for

from lindoma.core.queue_settings import QueueSettings, save_queue_settings

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def playing(monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    """Create a session with a full queue behind the message that plays."""
    save_queue_settings(QueueSettings(size=2))
    session = Session(monkeypatch)
    session.speakers.hold()
    with session:
        session.push("one")
        assert wait_for(lambda: session.speakers.started)
        session.push("two", "three")
        assert wait_for(lambda: len(session.controller.pending_messages) == 3)
        yield session


def test_queue_is_spoken_after_the_broadcast(playing: Session) -> None:
    playing.chat.end()
    assert wait_for(lambda: any("завершена" in text for text, _kind in playing.statuses))
    playing.speakers.free.set()
    assert wait_for(lambda: not playing.controller.running)
    assert playing.speakers.finished == ["one", "two", "three"]
    assert playing.controller.error is None
    assert playing.statuses[-1] == ("Трансляция завершена", "stopped")


def test_stop_interrupts_the_rest_of_the_queue(playing: Session) -> None:
    playing.chat.end()
    assert wait_for(lambda: any("завершена" in text for text, _kind in playing.statuses))
    playing.controller.stop()
    assert not playing.controller.running
    assert playing.speakers.finished == []
    assert playing.statuses[-1] == ("Остановлено", "stopped")


def test_revoked_subscription_stops_at_once(playing: Session) -> None:
    playing.chat.fatal_disconnect_reason = "Подписка на чат отозвана"
    playing.chat.end()
    assert wait_for(lambda: not playing.controller.running)
    assert playing.speakers.finished == []
    assert str(playing.controller.error) == "Подписка на чат отозвана"
