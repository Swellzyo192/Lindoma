"""Desktop session/Helix contracts. SDK tests exercise real shipped methods, not a stub Client."""

import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from lindoma.chat.listeners import TwitchListener
from lindoma.chat.twitch_session import (
    TwitchChannelError,
    TwitchSessionError,
    normalize_twitch_channel,
)


class Channels(unittest.TestCase):
    def test_extract_from_accepted_input_before_any_network(self):
        for text in [
            "room_123",
            " @Room_123 ",
            "#room_123",
            "https://www.twitch.tv/room_123/",
            "HTTPS://M.TWITCH.TV/Room_123?private=value",
            "twitch.tv/room_123/chat",
            "https://www.twitch.tv/popout/room_123/chat?popout=1",
        ]:
            with self.subTest(text=text):
                self.assertEqual(normalize_twitch_channel(text), "room_123")

    def test_non_channel_link_not_sent_or_echoed(self):
        for text in [
            "https://twitch.tv/videos/123",
            "https://www.twitch.tv/directory",
            "https://outside.invalid/private",
            "/channel",
            "https://twitch.tv/room/name",
            "https://twitch.tv:777/room",
            "https://twitch.tv@outside.invalid/room",
            "https://www.twitch.tv/",
            "not a login",
            "https://www.twitch.tv/a%2Fb",
            "a" * 26,
        ]:
            with self.subTest(text=text), self.assertRaises(TwitchChannelError) as err:
                normalize_twitch_channel(text)
            self.assertEqual(err.exception.code, "invalid_channel")
            self.assertEqual(str(err.exception), "Invalid Twitch channel input.")


try:
    import twitchio
except ImportError:
    twitchio = None


@unittest.skipIf(twitchio is None, "Install the shipped TwitchIO dependency")
class TwitchSDKSession(unittest.IsolatedAsyncioTestCase):
    async def drive(self, target, *, response="ok"):
        from twitchio.eventsub.websockets import Websocket
        from twitchio.exceptions import HTTPException
        from twitchio.http import HTTPClient

        events = []
        client = TwitchListener()
        tokens = []

        def resolver(rejected_token=None):
            tokens.append(rejected_token)
            return "project", "test-two" if rejected_token else "test-one"

        async def handshake(this, *, fail_once):
            this._session_id = "local-session"

        async def mock_http(this, route):
            parts = urlsplit(route.url)
            if parts.path == "/oauth2/validate":
                return {
                    "user_id": "701",
                    "client_id": "project",
                    "login": "reader",
                    "scopes": ["user:read:chat"],
                    "expires_in": 3600,
                }
            if parts.path.endswith("/users"):
                params = parse_qs(parts.query)
                events.append(("lookup", params.get("login")))
                if response == "rotate" and route.headers.get("Authorization") == "Bearer test-one":
                    raise HTTPException(status=401, extra={"message": "invalid access token"})
                if params.get("login") != ["room_123"] or response == "missing":
                    return {"data": []}
                return {
                    "data": [
                        dict(
                            id="702",
                            login="room_123",
                            display_name="Room_123",
                            type="",
                            broadcaster_type="",
                            description="",
                            profile_image_url="",
                            offline_image_url="",
                            created_at="2025-01-01T00:00:00Z",
                        )
                    ]
                }
            if parts.path.endswith("/eventsub/subscriptions"):
                data = route.json
                events.append(
                    ("subscribe", data["type"], data["condition"], data["transport"]["method"])
                )
                if response == "forbidden":
                    raise HTTPException(status=403, extra={"message": "private response"})
                return {"data": [{"id": "local-sub"}]}
            raise AssertionError("Unexpected service call")

        log = Mock()
        with (
            patch.object(client, "_resolve_credentials", side_effect=resolver),
            patch.object(HTTPClient, "request", mock_http),
            patch.object(Websocket, "connect", handshake),
            patch("lindoma.chat.listeners.get_logger", return_value=log),
            patch("lindoma.core.privacy.require_network"),
        ):
            try:
                await client.connect(target)
                self.assertTrue(client.connected)
            finally:
                await client.disconnect()
        return events, tokens, log

    async def test_real_client_subscribes_for_pasted_link(self):
        events, tokens, log = await self.drive("https://www.twitch.tv/Room_123/?sensitive=private")
        self.assertEqual(
            events,
            [
                ("lookup", ["room_123"]),
                (
                    "subscribe",
                    "channel.chat.message",
                    {"broadcaster_user_id": "702", "user_id": "701"},
                    "websocket",
                ),
            ],
        )
        self.assertEqual(tokens, [None])
        self.assertNotIn("sensitive", repr(log.mock_calls))

    async def test_real_sdk_managed_401_rotated_once_by_lindoma(self):
        events, tokens, _ = await self.drive("#Room_123", response="rotate")
        self.assertEqual(tokens, [None, "test-one"])
        self.assertEqual([x[0] for x in events], ["lookup", "lookup", "subscribe"])

    async def test_lookup_and_forbidden_are_distinct_safe_failures(self):
        for fixture, code in [("missing", "channel_not_found"), ("forbidden", "forbidden")]:
            with self.subTest(fixture=fixture), self.assertRaises(TwitchSessionError) as err:
                await self.drive("Room_123", response=fixture)
            self.assertEqual(err.exception.code, code)
            self.assertNotIn("private response", str(err.exception))
