"""The text a running chat session speaks."""

from __future__ import annotations

import pytest
from stream_session import SILERO_VOICE, VOICE, Session, wait_for

from lindoma.core.message_filters import FilterSettings


@pytest.mark.parametrize(("voice", "spoken"), [(SILERO_VOICE, "сорок два"), (VOICE, "42 😀")])
def test_only_silero_gets_prepared_text(
    monkeypatch: pytest.MonkeyPatch, voice: str, spoken: str
) -> None:
    with Session(monkeypatch, voice=voice) as session:
        session.push("42 😀")
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == [spoken]


def test_rejected_texts_are_counted_and_do_not_stop_the_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = FilterSettings(cooldown_seconds=0.0, swear_words=["сорок"])
    session = Session(monkeypatch, voice=SILERO_VOICE, settings=settings)
    with session:
        session.push("42", "43", "44", "7" * 500, "ок")
        assert wait_for(lambda: session.controller.played == 1)
        assert session.controller.running
    assert session.engine.spoken == ["ок"]
    assert session.controller._dropped_by_reason == {"blocked_word": 3, "expanded_length": 1}
    assert not [text for text, kind in session.statuses if kind == "error"]


def test_stream_limit_cuts_before_the_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = FilterSettings(cooldown_seconds=0.0, stream_text_limit=3, swear_words=["крол"])
    with Session(monkeypatch, settings=settings) as session:
        session.push("да крол")
        assert wait_for(lambda: session.controller.played == 1)
    assert session.speakers.finished == ["да "]
