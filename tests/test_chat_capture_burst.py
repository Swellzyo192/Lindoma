"""Receive-path regressions using the shipped SDKs without network or audio."""

import asyncio
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from lindoma.chat.listeners import ChatEventListener, TwitchListener, YouTubeListener
from lindoma.chat.twitch_session import TwitchSessionError
from lindoma.chat.youtube_text import YouTubeTextProcessor


def chat_action(n, *, photo=False):
    data = {
        "id": str(n),
        "message": {"runs": [{"text": str(n)}]},
        "authorName": {"simpleText": "reader"},
        "authorExternalChannelId": "reader",
    }
    if photo:
        data["authorPhoto"] = {"thumbnails": [{"url": "unused"}]}
    return {"addChatItemAction": {"item": {"liveChatTextMessageRenderer": data}}}


class TextOnlyBatch(unittest.TestCase):
    def test_metadata_is_optional_and_non_chat_events_do_not_become_speech(self):
        actions = [
            chat_action(1),
            {"removeChatItemAction": {}},
            None,
            chat_action(2, photo=True),
            {"addChatItemAction": {"item": {"unknownRenderer": {"text": "never"}}}},
            {
                "addChatItemAction": {
                    "item": {
                        "liveChatPaidMessageRenderer": {
                            "message": {
                                "runs": [{"text": "hi "}, {"emoji": {"shortcuts": [":wave:"]}}]
                            }
                        }
                    }
                }
            },
        ]
        result = YouTubeTextProcessor().process([{"chatdata": iter(actions), "timeout": 1.25}])
        self.assertEqual(
            [(i.author.name, i.message) for i in result.items],
            [("reader", "1"), ("reader", "2"), ("?", "hi :wave:")],
        )
        self.assertEqual(result.interval, 1.25)


class YouTubeCapture(unittest.IsolatedAsyncioTestCase):
    async def test_real_pytchat_get_and_threaded_listener_receive_dense_batch(self):
        try:
            from pytchat.core.pytchat import PytchatCore
        except ImportError as e:
            self.skipTest(str(e))

        listener = YouTubeListener()
        seen = []
        complete = threading.Event()
        actions = [chat_action(i, photo=i % 2 == 0) for i in range(1000)]
        actions.append(chat_action(999))  # same platform ID retried in same batch

        def receive(msg):
            n = int(msg.message)
            if n == 557:
                raise RuntimeError("private message")
            seen.append(n)
            if n == 999:
                complete.set()

        listener.set_event_listener(ChatEventListener(on_message=receive))
        log = Mock()
        with (
            patch.object(PytchatCore, "_setup", lambda _: None),
            patch.object(
                PytchatCore,
                "_get_chat_component",
                return_value={"chatdata": actions, "timeout": 3600},
            ),
            patch("lindoma.core.privacy.require_network"),
            patch("lindoma.chat.listeners.get_logger", return_value=log),
        ):
            try:
                await listener.connect("abcdefghijk")
                self.assertTrue(await asyncio.to_thread(complete.wait, 2))
            finally:
                await listener.disconnect()
        self.assertEqual(seen, [n for n in range(1000) if n != 557])
        log.log.assert_called_once_with(
            "chat_capture_gap", level="warning", platform="youtube", reason="handler_error", count=1
        )


class TwitchCapture(unittest.IsolatedAsyncioTestCase):
    async def drive(self, *, status=200, before=500, after=500, early_limit=1024):
        try:
            from twitchio.eventsub.websockets import Websocket
            from twitchio.exceptions import HTTPException
            from twitchio.http import HTTPClient
        except ImportError as e:
            self.skipTest(str(e))
        listener = TwitchListener("local", "fixture")
        listener._EARLY_LIMIT = early_limit
        seen = []

        def receive(msg):
            self.assertTrue(listener.connected)
            seen.append(int(msg.message))

        listener.set_event_listener(ChatEventListener(on_message=receive))
        sock = None

        async def handshake(this, *, fail_once):
            nonlocal sock
            this._session_id = "local-session"
            sock = this

        async def dispatch(n):
            event = {
                "message_id": str(n),
                "message": {"text": str(n), "fragments": []},
                "broadcaster_user_id": "2",
                "broadcaster_user_login": "room",
                "broadcaster_user_name": "Room",
                "chatter_user_id": "7",
                "chatter_user_login": "reader",
                "chatter_user_name": "Reader",
                "message_type": "text",
                "color": "",
                "channel_points_custom_reward_id": None,
                "channel_points_animation_id": None,
                "reply": None,
                "cheer": None,
                "badges": [],
                "source_broadcaster_user_id": None,
            }
            await sock._process_notification(
                {
                    "metadata": {"subscription_type": "channel.chat.message"},
                    "payload": {"event": event, "subscription": {}},
                }
            )

        async def mock_http(this, route):
            path = urlsplit(route.url).path
            if path == "/oauth2/validate":
                return {
                    "user_id": "1",
                    "client_id": "local",
                    "login": "reader",
                    "scopes": ["user:read:chat"],
                    "expires_in": 3600,
                }
            if path.endswith("/users"):
                return {
                    "data": [
                        dict(
                            id="2",
                            login="room",
                            display_name="Room",
                            type="",
                            broadcaster_type="",
                            description="",
                            profile_image_url="",
                            offline_image_url="",
                            created_at="2025-01-01T00:00:00Z",
                        )
                    ]
                }
            if path.endswith("/eventsub/subscriptions"):
                for n in range(before):
                    await dispatch(n)
                await asyncio.sleep(0)
                self.assertFalse(seen, "Do not forward before REST confirmation")
                if status != 200:
                    raise HTTPException(status=status, extra={"message": "fixture"})
                return {"data": [{"id": "test-sub"}]}
            raise AssertionError("Unexpected transport")

        log = Mock()
        with (
            patch.object(HTTPClient, "request", mock_http),
            patch.object(Websocket, "connect", handshake),
            patch("lindoma.core.privacy.require_network"),
            patch("lindoma.chat.listeners.get_logger", return_value=log),
        ):
            try:
                if status != 200:
                    with self.assertRaises(TwitchSessionError):
                        await listener.connect("room")
                else:
                    await listener.connect("room")
                    for n in range(before, before + after):
                        await dispatch(n)
                    await asyncio.sleep(0)
            finally:
                await listener.disconnect()
        return seen, log

    async def test_real_eventsub_dispatch_1000_messages_in_order_across_handshake(self):
        seen, _ = await self.drive()
        self.assertEqual(seen, list(range(1000)))

    async def test_early_data_not_forwarded_when_subscription_denied(self):
        seen, _ = await self.drive(status=403, before=4)
        self.assertEqual(seen, [])

    async def test_handshake_buffer_bounded_and_reports_gap(self):
        seen, log = await self.drive(before=4, after=1, early_limit=2)
        self.assertEqual(seen, [0, 1, 4])
        log.log.assert_any_call(
            "chat_capture_gap",
            level="warning",
            platform="twitch",
            reason="handshake_overflow",
            count=2,
        )
