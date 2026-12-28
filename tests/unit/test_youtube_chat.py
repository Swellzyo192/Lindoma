"""The YouTube chat is read as its page reads it; only the transport is replaced."""

from __future__ import annotations

import asyncio
import json
from functools import partial
from typing import TYPE_CHECKING

import httpx
import pytest
from stream_session import wait_for

from lindoma.chat import listeners
from lindoma.chat.listeners import ChatEventListener, YouTubeListener
from lindoma.chat.youtube_chat import YouTubeChat
from lindoma.chat.youtube_text import read_items
from lindoma.core.runtime import SimpleModeController

if TYPE_CHECKING:
    from collections.abc import Callable

    from lindoma.chat.listeners import ChatMessage

VIDEO = "abcdefghijk"
# Encoded by pytchat for "UCowner" and VIDEO.
NAMED_CHAT = "0ofMyAMxGihDaGdxRmdvSFZVTnZkMjVsY2hJTFlXSmpaR1ZtWjJocGFtc2dBUT09MAGCAQIIAQ%3D%3D"
Answer = dict[str, object] | int | Exception
ERROR: Answer = {"error": {}}


def _view(continuation: str) -> dict[str, object]:
    return {"continuation": {"reloadContinuationData": {"continuation": continuation}}}


def _chat_page(contents: dict[str, object]) -> str:
    data = json.dumps({"contents": contents})
    return f'{{"INNERTUBE_CONTEXT":{{"client":{{}}}},"x":1}};window["ytInitialData"] = {data};'


MENU = {"sortFilterSubMenuRenderer": {"subMenuItems": [_view("top"), _view("all")]}}
HEADER = {"liveChatHeaderRenderer": {"viewSelector": MENU}}
CHAT = _chat_page({"liveChatRenderer": {"header": HEADER}})
NO_CHAT = _chat_page({"messageRenderer": {}})
STREAM = '"channelId":"UCowner","channelId":"UCother"'


def _action(text: str, **fields: object) -> dict[str, object]:
    data = {
        "id": text,
        "message": {"runs": [{"text": text}]},
        "authorName": {"simpleText": "reader"},
        **fields,
    }
    return {"addChatItemAction": {"item": {"liveChatTextMessageRenderer": data}}}


def _answer(*texts: str, kind: str = "timedContinuationData") -> dict[str, object]:
    chat = {
        "continuations": [{kind: {"continuation": "next", "timeoutMs": 1}}],
        "actions": [_action(text) for text in texts],
    }
    return {"continuationContents": {"liveChatContinuation": chat}}


class YouTube:
    """Answers the polls in turn, then with silence."""

    def __init__(self) -> None:
        self.page = CHAT
        self.answers: list[Answer] = [_answer("history")]
        self.asked: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.params["v"] == VIDEO
            return httpx.Response(200, text=self.page if "chat" in request.url.path else STREAM)
        self.asked.append(json.loads(request.content)["continuation"])
        answer = self.answers.pop(0) if self.answers else _answer()
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer)
        return httpx.Response(200, json=answer)


@pytest.fixture
def youtube(monkeypatch: pytest.MonkeyPatch) -> YouTube:
    server = YouTube()
    client = partial(httpx.Client, transport=httpx.MockTransport(server))
    monkeypatch.setattr("lindoma.chat.youtube_chat.httpx.Client", client)
    monkeypatch.setattr(listeners, "_RETRY_SECONDS", 0.0)
    return server


class Session:
    """A listener with the messages it handed over."""

    def __init__(self) -> None:
        self.messages: list[ChatMessage] = []
        self.listener = YouTubeListener()
        self.listener.set_event_listener(ChatEventListener(on_message=self.messages.append))

    @property
    def texts(self) -> list[str]:
        return [message.message for message in self.messages]

    async def until(self, done: Callable[[], bool]) -> None:
        assert await asyncio.to_thread(wait_for, done)

    async def end(self) -> bool:
        return await asyncio.wait_for(self.listener.wait_disconnected(), 5)


@pytest.mark.asyncio
async def test_new_messages_of_the_whole_chat_are_read(youtube: YouTube) -> None:
    youtube.answers.append(_answer(" hello "))
    session = Session()
    await session.listener.connect(f"https://www.youtube.com/watch?v={VIDEO}")
    await session.until(lambda: bool(session.messages))
    await session.listener.disconnect()
    message = session.messages[0]
    assert (message.user, message.message) == ("reader", "hello")
    assert (message.platform, message.channel) == ("youtube", VIDEO)
    assert youtube.asked[:2] == ["all", "next"]
    assert not session.listener.connected
    assert not await session.end()


@pytest.mark.parametrize(
    "over", [{}, _answer(kind="playerSeekContinuationData")], ids=["no contents", "replay"]
)
@pytest.mark.asyncio
async def test_finished_broadcast_is_not_an_error(
    youtube: YouTube, over: dict[str, object]
) -> None:
    youtube.answers += [_answer("last"), over]
    session = Session()
    await session.listener.connect(VIDEO)
    assert await session.end()
    assert session.listener.fatal_disconnect_reason is None
    assert session.texts == ["last"]


@pytest.mark.asyncio
async def test_interruption_repeats_and_loses_nothing(youtube: YouTube) -> None:
    lost = httpx.RemoteProtocolError("disconnected")
    youtube.answers += [_answer("one"), lost, 503, 429, _answer("one", "two")]
    session = Session()
    await session.listener.connect(VIDEO)
    await session.until(lambda: "two" in session.texts)
    await session.listener.disconnect()
    assert session.texts == ["one", "two"]


@pytest.mark.parametrize(
    ("answers", "error", "polls"),
    [
        ([httpx.ConnectError("offline")] * 20, "ConnectError", listeners._POLL_ATTEMPTS),
        ([403], "HTTPStatusError", 1),
        ([_answer(kind="unknown")], "UnknownAnswerError", 1),
        ([ERROR], "UnknownAnswerError", 1),
    ],
)
@pytest.mark.asyncio
async def test_lasting_error_stops_the_chat(
    youtube: YouTube, answers: list[Answer], error: str, polls: int
) -> None:
    youtube.answers += answers
    session = Session()
    await session.listener.connect(VIDEO)
    assert not await session.end()
    assert session.listener.fatal_disconnect_reason == f"YouTube-чат: ошибка опроса: {error}"
    assert len(youtube.asked) == 1 + polls


@pytest.mark.asyncio
async def test_stream_without_a_chat_is_named(youtube: YouTube) -> None:
    youtube.page = NO_CHAT
    youtube.answers = [{}]
    with pytest.raises(RuntimeError, match="нет чата"):
        await YouTubeListener().connect(VIDEO)


def test_age_restricted_chat_is_asked_by_name(youtube: YouTube) -> None:
    youtube.page = NO_CHAT
    YouTubeChat(VIDEO).close()
    assert youtube.asked == [NAMED_CHAT]


@pytest.mark.asyncio
async def test_failing_handler_costs_one_message(youtube: YouTube) -> None:
    youtube.answers.append(_answer(*map(str, range(600)), "598"))
    seen: list[str] = []

    def receive(message: ChatMessage) -> None:
        if message.message == "557":
            raise RuntimeError
        seen.append(message.message)

    session = Session()
    session.listener.set_event_listener(ChatEventListener(on_message=receive))
    await session.listener.connect(VIDEO)
    await session.until(lambda: len(youtube.asked) > 2)
    await session.listener.disconnect()
    assert seen == [str(number) for number in range(600) if number != 557]


@pytest.mark.parametrize(("timeout", "seconds"), [(3250, 3.25), (None, 5.0), (10**16, 60.0)])
def test_poll_interval_is_kept_within_reason(
    youtube: YouTube, timeout: int | None, seconds: float
) -> None:
    timed = {"timedContinuationData": {"continuation": "next", "timeoutMs": timeout}}
    chat = {"liveChatContinuation": {"continuations": [timed]}}
    youtube.answers = [{"continuationContents": chat}]
    assert YouTubeChat(VIDEO).interval == seconds


@pytest.mark.asyncio
async def test_page_without_a_channel_is_tried_again_and_explained(youtube: YouTube) -> None:
    youtube.page = "<html></html>"
    statuses: list[str] = []

    def note(text: str, _kind: str) -> None:
        statuses.append(text)

    controller = SimpleModeController(platform="youtube", reconnect_delay=0.01, on_status=note)
    with pytest.raises(RuntimeError, match="3 попытки"):
        await controller._supervise(YouTubeListener(), VIDEO, asyncio.Event())
    assert sum("неожиданный ответ YouTube" in text for text in statuses) == 2


def test_text_needs_no_pictures_and_skips_service_actions() -> None:
    paid = {"message": {"runs": [{"text": "hi "}, {"emoji": {"shortcuts": [":wave:"]}}]}}
    actions: list[object] = [
        _action("1"),
        {"removeChatItemAction": {}},
        None,
        _action("2", authorPhoto={"thumbnails": [{"url": "one size"}]}),
        _action("3", message={"runs": [{"emoji": {"emojiId": "🙂"}}]}),
        _action("4", message={"runs": [{"emoji": {"emojiId": "x/y", "isCustomEmoji": True}}]}),
        {"addChatItemAction": {"item": {"unknownRenderer": {"text": "never"}}}},
        {"addChatItemAction": {"item": {"liveChatPaidMessageRenderer": paid}}},
        {"addChatItemAction": {"item": {"liveChatMembershipItemRenderer": {"id": "5"}}}},
    ]
    assert [(item.author, item.message) for item in read_items(actions)] == [
        ("reader", "1"),
        ("reader", "2"),
        ("reader", "🙂"),
        ("?", "hi :wave:"),
        ("?", "Welcome New Member!"),
    ]
