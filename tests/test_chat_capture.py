"""Receive path through the real TwitchIO and pytchat; only the transport is replaced."""

from __future__ import annotations

import asyncio
import threading
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

import pytest
from pytchat.core.pytchat import PytchatCore
from twitchio.eventsub.websockets import Websocket
from twitchio.exceptions import HTTPException
from twitchio.http import HTTPClient

from lindoma.chat.listeners import ChatEventListener, ChatMessage, TwitchListener, YouTubeListener
from lindoma.chat.twitch_session import SessionFailure, TwitchSessionError
from lindoma.chat.youtube_text import YouTubeTextProcessor

if TYPE_CHECKING:
    from twitchio.http import Route

USER = {
    "id": "702",
    "login": "room_123",
    "display_name": "Room_123",
    "type": "",
    "broadcaster_type": "",
    "description": "",
    "profile_image_url": "",
    "offline_image_url": "",
    "created_at": "2025-01-01T00:00:00Z",
}


class FakeTwitch:
    """Answers Helix calls and pushes chat events through TwitchIO's own parser."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.socket: Websocket | None = None
        self.lookups: list[list[str]] = []
        self.early = 0
        self.rejected_tokens: set[str] = set()
        self.users: list[dict[str, str]] = [USER]
        self.subscribe_status = 200
        self.revoked = False
        twitch = self

        async def handshake(socket: Websocket, **_options: bool) -> None:
            socket._session_id = "local-session"
            twitch.socket = socket

        async def request(_client: HTTPClient, route: Route) -> object:
            return await twitch.answer(route)

        monkeypatch.setattr(Websocket, "connect", handshake)
        monkeypatch.setattr(HTTPClient, "request", request)

    async def answer(self, route: Route) -> object:
        url = urlsplit(route.url)
        if url.path == "/oauth2/validate":
            return {
                "user_id": "701",
                "client_id": "app",
                "login": "reader",
                "scopes": ["user:read:chat"],
                "expires_in": 3600,
            }
        if url.path.endswith("/users"):
            self.lookups.append(parse_qs(url.query)["login"])
            if route.headers.get("Authorization", "").removeprefix("Bearer ") in (
                self.rejected_tokens
            ):
                raise HTTPException(status=401, extra={"message": "invalid access token"})
            return {"data": self.users}
        assert url.path.endswith("/eventsub/subscriptions")
        for number in range(self.early):
            await self.push(number)
        if self.revoked:
            await self.revoke()
        if self.subscribe_status != 200:
            raise HTTPException(status=self.subscribe_status, extra={"message": "private"})
        return {"data": [{"id": "local-sub"}]}

    async def revoke(self) -> None:
        assert self.socket is not None
        subscription = {
            "id": "local-sub",
            "status": "authorization_revoked",
            "type": "channel.chat.message",
            "version": "1",
            "cost": 0,
            "transport": {"method": "websocket", "session_id": "local-session"},
            "created_at": "2025-01-01T00:00:00Z",
        }
        revocation: Any = {"payload": {"subscription": subscription}}
        await self.socket._process_revocation(revocation)
        await asyncio.sleep(0)

    async def push(self, number: int) -> None:
        event: dict[str, object] = {
            "message_id": str(number),
            "message": {"text": str(number), "fragments": []},
            "broadcaster_user_id": "702",
            "broadcaster_user_login": "room_123",
            "broadcaster_user_name": "Room_123",
            "chatter_user_id": "7",
            "chatter_user_login": "viewer",
            "chatter_user_name": "Viewer",
            "message_type": "text",
            "color": "",
            "channel_points_custom_reward_id": None,
            "channel_points_animation_id": None,
            "reply": None,
            "cheer": None,
            "badges": [],
            "source_broadcaster_user_id": None,
        }
        assert self.socket is not None
        notification: Any = {
            "metadata": {"subscription_type": "channel.chat.message"},
            "payload": {"event": event, "subscription": {}},
        }
        await self.socket._process_notification(notification)
        await asyncio.sleep(0)


@pytest.fixture
def twitch(monkeypatch: pytest.MonkeyPatch) -> FakeTwitch:
    return FakeTwitch(monkeypatch)


@pytest.mark.asyncio
async def test_messages_sent_during_the_subscription_arrive_in_order(twitch: FakeTwitch) -> None:
    listener = TwitchListener("app", "manual")
    seen: list[str] = []

    def receive(message: ChatMessage) -> None:
        assert listener.connected
        seen.append(message.message)

    listener.set_event_listener(ChatEventListener(on_message=receive))
    twitch.early = 300
    await listener.connect("https://www.twitch.tv/Room_123?private=value")
    try:
        for number in range(300, 600):
            await twitch.push(number)
    finally:
        await listener.disconnect()
    assert seen == [str(number) for number in range(600)]
    assert twitch.lookups == [["room_123"]]


@pytest.mark.asyncio
async def test_early_messages_of_a_refused_subscription_are_not_read(twitch: FakeTwitch) -> None:
    listener = TwitchListener("app", "manual")
    seen: list[ChatMessage] = []
    listener.set_event_listener(ChatEventListener(on_message=seen.append))
    twitch.early = 3
    twitch.subscribe_status = 403
    with pytest.raises(TwitchSessionError) as error:
        await listener.connect("room_123")
    assert error.value.code is SessionFailure.FORBIDDEN
    assert "private" not in str(error.value)
    assert seen == []


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 503])
async def test_revocation_during_the_subscription_is_a_final_error(
    twitch: FakeTwitch, status: int
) -> None:
    listener = TwitchListener("app", "manual")
    twitch.revoked = True
    twitch.subscribe_status = status
    with pytest.raises(TwitchSessionError, match="отозван") as error:
        await listener.connect("room_123")
    assert error.value.code is SessionFailure.REVOKED
    assert not listener.connected


@pytest.mark.asyncio
async def test_unknown_channel_is_a_final_error(twitch: FakeTwitch) -> None:
    twitch.users = []
    with pytest.raises(TwitchSessionError) as error:
        await TwitchListener("app", "manual").connect("room_123")
    assert error.value.code is SessionFailure.CHANNEL_NOT_FOUND


@pytest.mark.asyncio
async def test_401_hidden_by_twitchio_renews_the_token_once(
    twitch: FakeTwitch, monkeypatch: pytest.MonkeyPatch
) -> None:
    listener = TwitchListener()
    asked: list[str | None] = []

    def resolve(rejected_token: str | None = None) -> tuple[str, str]:
        asked.append(rejected_token)
        return "app", "second" if rejected_token else "first"

    monkeypatch.setattr(listener, "_resolve_credentials", resolve)
    twitch.rejected_tokens = {"first"}
    await listener.connect("room_123")
    try:
        assert listener.connected
        assert asked == [None, "first"]
    finally:
        await listener.disconnect()


@pytest.mark.asyncio
async def test_failing_handler_does_not_end_the_twitch_session(twitch: FakeTwitch) -> None:
    listener = TwitchListener("app", "manual")
    seen: list[str] = []

    def receive(message: ChatMessage) -> None:
        if message.message == "0":
            raise RuntimeError
        seen.append(message.message)

    listener.set_event_listener(ChatEventListener(on_message=receive))
    twitch.early = 2
    await listener.connect("room_123")
    await listener.disconnect()
    assert seen == ["1"]


def chat_action(number: int, **fields: object) -> dict[str, object]:
    data = {
        "id": str(number),
        "message": {"runs": [{"text": str(number)}]},
        "authorName": {"simpleText": "reader"},
        **fields,
    }
    return {"addChatItemAction": {"item": {"liveChatTextMessageRenderer": data}}}


def test_youtube_text_needs_no_pictures_and_skips_service_actions() -> None:
    paid = {"message": {"runs": [{"text": "hi "}, {"emoji": {"shortcuts": [":wave:"]}}]}}
    actions: list[object] = [
        chat_action(1),
        {"removeChatItemAction": {}},
        None,
        chat_action(2, authorPhoto={"thumbnails": [{"url": "one size"}]}),
        chat_action(3, message={"runs": [{"emoji": {"emojiId": "🙂"}}]}),
        chat_action(4, message={"runs": [{"emoji": {"emojiId": "x/y", "isCustomEmoji": True}}]}),
        {"addChatItemAction": {"item": {"unknownRenderer": {"text": "never"}}}},
        {"addChatItemAction": {"item": {"liveChatPaidMessageRenderer": paid}}},
        {"addChatItemAction": {"item": {"liveChatMembershipItemRenderer": {"id": "5"}}}},
    ]
    batch = YouTubeTextProcessor().process([None, {"chatdata": iter(actions), "timeout": 1.25}])
    assert [(item.author.name, item.message) for item in batch.items] == [
        ("reader", "1"),
        ("reader", "2"),
        ("reader", "🙂"),
        ("?", "hi :wave:"),
        ("?", "Welcome New Member!"),
    ]
    assert batch.interval == 1.25


@pytest.mark.asyncio
async def test_youtube_burst_survives_small_avatars_and_a_failing_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    small = {"thumbnails": [{"url": "one size"}]}
    actions = [chat_action(number, authorPhoto=small) for number in range(1000)]
    actions.append(chat_action(998))  # the platform repeats an id
    actions.append(chat_action(1000))
    component: dict[str, object] = {"chatdata": actions, "timeout": 3600}

    def setup(_core: PytchatCore) -> None:
        """Skip the request for the first continuation."""

    def poll(_core: PytchatCore) -> dict[str, object]:
        return component

    monkeypatch.setattr(PytchatCore, "_setup", setup)
    monkeypatch.setattr(PytchatCore, "_get_chat_component", poll)
    seen: list[int] = []
    complete = threading.Event()

    def receive(message: ChatMessage) -> None:
        number = int(message.message)
        if number == 557:
            raise RuntimeError
        seen.append(number)
        if number == 1000:
            complete.set()

    listener = YouTubeListener()
    listener.set_event_listener(ChatEventListener(on_message=receive))
    await listener.connect("https://www.youtube.com/live/abcdefghijk")
    try:
        assert await asyncio.to_thread(complete.wait, 5)
        assert listener.fatal_disconnect_reason is None
    finally:
        await listener.disconnect()
    assert seen == [number for number in range(1001) if number != 557]
