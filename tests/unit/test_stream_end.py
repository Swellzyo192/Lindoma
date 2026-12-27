"""The end of a broadcast: what is queued is spoken, unless the session has to stop."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from pytchat.core.pytchat import PytchatCore
from stream_session import Session, wait_for

from lindoma.chat.listeners import ChatEventListener, ChatMessage, YouTubeListener
from lindoma.core.queue_settings import QueueSettings, save_queue_settings

if TYPE_CHECKING:
    from collections.abc import Iterator

VIDEO = "abcdefghijk"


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


def _answer(monkeypatch: pytest.MonkeyPatch, *answers: dict[str, object] | None) -> None:
    """Let pytchat parse these answers of YouTube, one per poll."""
    left = list(answers)

    def setup(core: PytchatCore) -> None:
        core.continuation = "local"

    def contents(*_arguments: object) -> dict[str, object] | None:
        return left.pop(0)

    monkeypatch.setattr(PytchatCore, "_setup", setup)
    monkeypatch.setattr(PytchatCore, "_get_contents", contents)


def _live(text: str) -> dict[str, object]:
    renderer = {
        "id": text,
        "message": {"runs": [{"text": text}]},
        "authorName": {"simpleText": "reader"},
    }
    chat: dict[str, object] = {
        "continuations": [{"timedContinuationData": {"continuation": "local", "timeoutMs": 1}}],
        "actions": [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": renderer}}}],
    }
    return {"liveChatContinuation": chat}


@pytest.mark.parametrize(
    "final_answer",
    [
        None,
        {
            "liveChatContinuation": {
                "continuations": [{"playerSeekContinuationData": {"continuation": "local"}}],
            },
        },
    ],
)
@pytest.mark.asyncio
async def test_youtube_chat_without_contents_is_the_end_of_a_read_broadcast(
    monkeypatch: pytest.MonkeyPatch,
    final_answer: dict[str, object] | None,
) -> None:
    _answer(monkeypatch, _live("last"), final_answer)
    seen: list[ChatMessage] = []
    listener = YouTubeListener()
    listener.set_event_listener(ChatEventListener(on_message=seen.append))
    await listener.connect(VIDEO)
    try:
        assert await asyncio.wait_for(listener.wait_disconnected(), 3)
        assert listener.fatal_disconnect_reason is None
        assert [message.message for message in seen] == ["last"]
    finally:
        await listener.disconnect()


@pytest.mark.asyncio
async def test_youtube_chat_that_never_had_contents_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _answer(monkeypatch, None)
    listener = YouTubeListener()
    await listener.connect(VIDEO)
    try:
        assert not await asyncio.wait_for(listener.wait_disconnected(), 3)
        assert listener.fatal_disconnect_reason
    finally:
        await listener.disconnect()


@pytest.mark.asyncio
async def test_malformed_continuation_is_not_a_finished_broadcast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    malformed: dict[str, object] = {"liveChatContinuation": {"continuations": [{"": {}}]}}
    _answer(monkeypatch, _live("last"), malformed)
    listener = YouTubeListener()
    seen: list[ChatMessage] = []
    listener.set_event_listener(ChatEventListener(on_message=seen.append))
    await listener.connect(VIDEO)
    try:
        assert not await asyncio.wait_for(listener.wait_disconnected(), 3)
        assert (
            listener.fatal_disconnect_reason
            == "YouTube-чат: ошибка опроса: FailedExtractContinuation"
        )
        assert [message.message for message in seen] == ["last"]
    finally:
        await listener.disconnect()
