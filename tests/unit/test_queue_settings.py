"""The queue options: what is saved and what the session does with it."""

from __future__ import annotations

import time
from typing import Any

import pytest
from stream_session import Session, wait_for

from lindoma.core.queue_settings import (
    QueueSettings,
    load_queue_settings,
    save_queue_settings,
)
from lindoma.core.settings_store import update_settings
from lindoma.user_paths import current


def test_settings_survive_a_restart() -> None:
    assert load_queue_settings() == QueueSettings(pause_s=0.0, prepare_ahead=True, size=100)
    saved = QueueSettings(pause_s=1.5, prepare_ahead=False, size=7)
    save_queue_settings(saved)
    assert load_queue_settings() == saved


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        {"pause_s": "1", "prepare_ahead": 1, "size": 2.0},
        {"pause_s": -1, "prepare_ahead": None, "size": 0},
        {"pause_s": float("nan"), "size": True},
        {"pause_s": True, "size": 501},
    ],
)
def test_malformed_values_become_defaults(raw: object) -> None:
    def write(data: dict[str, Any]) -> None:
        data["queue"] = raw

    update_settings(current().settings_file, write)
    assert load_queue_settings() == QueueSettings()


def test_session_pauses_between_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    save_queue_settings(QueueSettings(pause_s=0.4))
    with Session(monkeypatch) as session:
        session.push("раз", "два")
        assert wait_for(lambda: session.speakers.finished == ["раз"])
        ended = time.monotonic()
        assert wait_for(lambda: len(session.speakers.started) == 2)
        assert time.monotonic() - ended > 0.3


def test_stop_does_not_wait_for_the_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    save_queue_settings(QueueSettings(pause_s=10))
    with Session(monkeypatch) as session:
        session.push("раз")
        assert wait_for(lambda: session.controller.played == 1)
        started = time.monotonic()
        session.controller.stop()
        assert time.monotonic() - started < 2


@pytest.mark.parametrize("ahead", [True, False])
def test_next_message_is_prepared_only_when_allowed(
    monkeypatch: pytest.MonkeyPatch, *, ahead: bool
) -> None:
    save_queue_settings(QueueSettings(prepare_ahead=ahead))
    with Session(monkeypatch) as session:
        session.speakers.hold()
        session.push("раз", "два")
        assert wait_for(lambda: session.speakers.started == ["раз"])
        assert wait_for(lambda: "два" in session.engine.spoken, timeout=0.5) is ahead
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 2)


def test_session_reads_the_saved_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    save_queue_settings(QueueSettings(size=2))
    with Session(monkeypatch) as session:
        session.engine.hold()
        session.push("раз")
        assert wait_for(lambda: session.engine.spoken)
        session.push("два", "три", "четыре")
        assert wait_for(lambda: _waiting(session) == ["раз", "три", "четыре"])


def _waiting(session: Session) -> list[str]:
    return [message.message for message in session.controller.pending_messages]
