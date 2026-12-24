"""Unit tests for chat/listeners.py."""

import asyncio
import pytest
import sys
from pathlib import Path
from datetime import datetime, timezone
from importlib import util as importlib_util
from unittest.mock import MagicMock

_p = Path(__file__).parent.parent.parent / "src" / "lindoma" / "chat" / "listeners.py"
_s = importlib_util.spec_from_file_location("lindoma.chat.listeners", str(_p))
_m = importlib_util.module_from_spec(_s)
sys.modules["lindoma.chat.listeners"] = _m
_s.loader.exec_module(_m)

ChatMessage = _m.ChatMessage
ChatEventListener = _m.ChatEventListener
TwitchListener = _m.TwitchListener
YouTubeListener = _m.YouTubeListener
KickListener = _m.KickListener


class _FakeHTTPError(Exception):
    """G5: stand-in for twitchio.exceptions.HTTPException - carries ``.status``
    so :func:`_twitch_connect_error` can classify it without a live twitchio."""

    def __init__(self, status: int):
        super().__init__(f"HTTP {status}")
        self.status = status


class TestChatMessage:
    def test_default_fields(self):
        msg = ChatMessage(
            user="testuser",
            message="hello",
            timestamp=datetime.now(timezone.utc),
            platform="twitch",
        )
        assert msg.user == "testuser"
        assert msg.message == "hello"
        assert msg.platform == "twitch"
        assert msg.user_color is None
        assert msg.is_subscriber is False
        assert msg.is_vip is False
        assert msg.is_mod is False
        assert msg.is_founder is False
        assert msg.badges == []
        assert msg.channel == ""

    def test_full_fields(self):
        msg = ChatMessage(
            user="vipmod",
            message="stream!",
            timestamp=datetime.now(timezone.utc),
            platform="twitch",
            user_color="#FF0000",
            is_subscriber=True,
            is_vip=True,
            is_mod=True,
            badges=["subscriber/12"],
            channel="testchannel",
        )
        assert msg.is_subscriber is True
        assert msg.is_vip is True
        assert msg.is_mod is True
        assert msg.user_color == "#FF0000"
        assert msg.badges == ["subscriber/12"]
        assert msg.channel == "testchannel"

    def test_platforms(self):
        for p in ("twitch", "youtube", "kick"):
            msg = ChatMessage(
                user="u", message="m", timestamp=datetime.now(timezone.utc), platform=p
            )
            assert msg.platform == p


class TestChatEventListener:
    def test_defaults(self):
        el = ChatEventListener()
        assert el.on_message is None
        assert el.on_disconnect is None
        assert el.on_connect is None

    def test_callbacks(self):
        called = []
        el = ChatEventListener(
            on_message=lambda m: called.append("msg"),
            on_connect=lambda: called.append("conn"),
            on_disconnect=lambda: called.append("disc"),
        )
        el.on_message(
            ChatMessage(
                user="u", message="m", timestamp=datetime.now(timezone.utc), platform="twitch"
            )
        )
        el.on_connect()
        el.on_disconnect()
        assert called == ["msg", "conn", "disc"]


class TestTwitchListener:
    def test_initial_state(self):
        l = TwitchListener()
        assert l._connected is False
        assert l._channel == ""
        assert l._client is None

    def test_set_event_listener(self):
        l = TwitchListener()
        l.set_event_listener(ChatEventListener())
        assert l._listener is not None

    @pytest.mark.asyncio
    async def test_connect_sets_state(self, monkeypatch):
        from unittest.mock import MagicMock, AsyncMock
        import sys
        import lindoma.core.twitch_auth as ta

        monkeypatch.setattr(
            ta,
            "get_valid_token",
            lambda env_path=None, **kw: ta.AuthResult(True, "test_value", "test_id"),
        )
        mock_client = MagicMock()
        # listen() is a decorator factory: returns a decorator that returns fn
        mock_client.listen = MagicMock(side_effect=lambda name=None: lambda fn: fn)
        mock_client.login = AsyncMock()
        mock_client.http.validate_token = AsyncMock(return_value=MagicMock(user_id="reader1"))
        mock_client.fetch_users = AsyncMock(return_value=[MagicMock(id="bcast1")])
        mock_client.subscribe_websocket = AsyncMock()
        monkeypatch.setattr(
            TwitchListener, "_validate_access", staticmethod(mock_client.http.validate_token)
        )
        ftwitchio = type(sys)("twitchio")
        ftwitchio.Client = MagicMock(return_value=mock_client)
        feventsub = type(sys)("twitchio.eventsub")
        feventsub.ChatMessageSubscription = MagicMock()
        monkeypatch.setitem(sys.modules, "twitchio", ftwitchio)
        monkeypatch.setitem(sys.modules, "twitchio.eventsub", feventsub)
        l = TwitchListener()
        await l.connect("testchannel")
        assert l._connected is True
        assert l._channel == "testchannel"
        ftwitchio.Client.assert_called_once_with(client_id="test_id")
        mock_client.login.assert_awaited_once()
        mock_client.subscribe_websocket.assert_awaited_once()
        await l.disconnect()

    @pytest.mark.asyncio
    async def test_send_message_noop(self):
        # send is a no-op stub until the message-pump step (twitchio v3
        # sends via message context, not the client)
        l = TwitchListener()
        result = await l.send_message("hello")
        assert result is None

    @pytest.mark.asyncio
    async def test_disconnect_resets(self):
        from unittest.mock import MagicMock, AsyncMock

        mock_client = MagicMock()
        mock_client.close = AsyncMock()
        l = TwitchListener()
        l._client = mock_client
        l._connected = True
        await l.disconnect()
        assert l._connected is False
        mock_client.close.assert_called_once()

    # --- G5: connect-error classification + mid-stream revocation ---

    def _patch_twitchio(self, monkeypatch, mock_client):
        """Install a fake twitchio whose Client() returns mock_client."""
        import sys
        from unittest.mock import MagicMock, AsyncMock

        monkeypatch.setenv("LINDOMA_TWITCH_CLIENT_ID", "test_id")
        monkeypatch.setenv("LINDOMA_TWITCH_TOKEN", "test_value")
        mock_client.listen = MagicMock(side_effect=lambda name=None: lambda fn: fn)
        mock_client.login = AsyncMock()
        monkeypatch.setattr(
            TwitchListener, "_validate_access", staticmethod(mock_client.http.validate_token)
        )
        ftwitchio = type(sys)("twitchio")
        ftwitchio.Client = MagicMock(return_value=mock_client)
        feventsub = type(sys)("twitchio.eventsub")
        feventsub.ChatMessageSubscription = MagicMock()
        monkeypatch.setitem(sys.modules, "twitchio", ftwitchio)
        monkeypatch.setitem(sys.modules, "twitchio.eventsub", feventsub)

    @pytest.mark.asyncio
    async def test_connect_401_raises_token_message(self, monkeypatch):
        from unittest.mock import MagicMock, AsyncMock

        mock_client = MagicMock()
        mock_client.http.validate_token = AsyncMock(side_effect=_FakeHTTPError(401))
        self._patch_twitchio(monkeypatch, mock_client)
        l = TwitchListener()
        with pytest.raises(RuntimeError) as ei:
            await l.connect("testchannel")
        msg = str(ei.value).lower()
        assert "токен" in msg
        assert "setup_twitch" in msg

    @pytest.mark.asyncio
    async def test_connect_403_raises_access_message(self, monkeypatch):
        from unittest.mock import MagicMock, AsyncMock

        mock_client = MagicMock()
        mock_client.http.validate_token = AsyncMock(side_effect=_FakeHTTPError(403))
        self._patch_twitchio(monkeypatch, mock_client)
        l = TwitchListener()
        with pytest.raises(RuntimeError) as ei:
            await l.connect("testchannel")
        assert "отказал в доступе" in str(ei.value)

    @pytest.mark.asyncio
    async def test_connect_network_error_reraises_for_reconnect(self, monkeypatch):
        from unittest.mock import MagicMock, AsyncMock

        mock_client = MagicMock()
        mock_client.http.validate_token = AsyncMock(side_effect=ConnectionError("dns"))
        self._patch_twitchio(monkeypatch, mock_client)
        l = TwitchListener()
        with pytest.raises(ConnectionError):
            await l.connect("testchannel")

    @pytest.mark.asyncio
    async def test_connect_5xx_reraises_for_reconnect(self, monkeypatch):
        from unittest.mock import MagicMock, AsyncMock

        mock_client = MagicMock()
        mock_client.http.validate_token = AsyncMock(side_effect=_FakeHTTPError(503))
        self._patch_twitchio(monkeypatch, mock_client)
        l = TwitchListener()
        with pytest.raises(ConnectionError, match="временно"):
            await l.connect("testchannel")

    @pytest.mark.asyncio
    async def test_subscription_revoked_sets_fatal_reason(self, monkeypatch):
        from unittest.mock import MagicMock, AsyncMock

        mock_client = MagicMock()
        registered = {}

        def listen(name=None):
            def deco(fn):
                registered[fn.__name__] = fn
                return fn

            return deco

        mock_client.listen = MagicMock(side_effect=listen)
        mock_client.login = AsyncMock()
        mock_client.http.validate_token = AsyncMock(return_value=MagicMock(user_id="reader1"))
        mock_client.fetch_users = AsyncMock(return_value=[MagicMock(id="bcast1")])
        mock_client.subscribe_websocket = AsyncMock()
        self._patch_twitchio(monkeypatch, mock_client)
        # re-install the capturing listen() (patch_twitchio set a no-op one)
        mock_client.listen = MagicMock(side_effect=listen)

        l = TwitchListener()
        await l.connect("testchannel")
        assert l.fatal_disconnect_reason is None
        handler = registered["event_subscription_revoked"]
        await handler(MagicMock())
        assert l.fatal_disconnect_reason is not None
        assert "отозвана" in l.fatal_disconnect_reason
        assert l._disconnected.is_set()
        await l.disconnect()


class TestYouTubeListener:
    def test_initial_state(self):
        l = YouTubeListener()
        assert l._connected is False
        assert l._channel == ""

    @pytest.mark.asyncio
    async def test_send_message_noop(self):
        l = YouTubeListener()
        result = await l.send_message("test")
        assert result is None


class TestKickListener:
    def test_initial_state(self):
        l = KickListener()
        assert l._connected is False
        assert l._channel == ""
        assert l._ws is None

    @pytest.mark.asyncio
    async def test_connect_opens_ws(self):
        from unittest.mock import MagicMock, AsyncMock
        import sys

        mock_ws = MagicMock()
        mock_ws.send = AsyncMock()
        mock_ws.close = AsyncMock()
        fws = type(sys)("websockets")
        fws.connect = AsyncMock(return_value=mock_ws)
        fjson = type(sys)("json")
        fjson.dumps = MagicMock(return_value="{}")
        sys.modules["websockets"] = fws
        sys.modules["json"] = fjson
        try:
            l = KickListener()
            await l.connect("testchannel")
            assert l._connected is True
            assert l._channel == "testchannel"
            fws.connect.assert_called_with("wss://ws.kick.com")
            mock_ws.send.assert_called()
        finally:
            sys.modules.pop("websockets", None)
            sys.modules.pop("json", None)

    @pytest.mark.asyncio
    async def test_disconnect_closes_ws(self):
        from unittest.mock import MagicMock, AsyncMock
        import sys

        mock_ws = MagicMock()
        mock_ws.close = AsyncMock()
        fws = type(sys)("websockets")
        fws.connect = AsyncMock()
        fjson = type(sys)("json")
        fjson.dumps = MagicMock(return_value="{}")
        sys.modules["websockets"] = fws
        sys.modules["json"] = fjson
        try:
            l = KickListener()
            l._ws = mock_ws
            l._connected = True
            await l.disconnect()
            assert l._connected is False
            mock_ws.close.assert_called_once()
        finally:
            sys.modules.pop("websockets", None)
            sys.modules.pop("json", None)


class TestKickRoomId:
    def test_deterministic(self):
        l = KickListener()
        id1 = l._room_id("testchannel")
        id2 = l._room_id("testchannel")
        assert id1 == id2
        assert isinstance(id1, int)
        assert 0 <= id1 < 100000


class TestYouTubeListener:
    """YouTubeListener reads live chat through a fake pytchat module."""

    def _fake_chat(self, items):
        """Fake LiveChat: get() returns a Chatdata-like wrapper whose .items
        yields `items` once, then an empty list forever."""
        chat = MagicMock()
        chat.is_alive.return_value = True
        delivered = []

        class _Chatdata:
            def __init__(self, items):
                self.items = items

        def _get():
            if not delivered:
                delivered.append(True)
                return _Chatdata(list(items))
            return _Chatdata([])

        chat.get.side_effect = _get
        return chat

    def _fake_item(self, author="Вася", message="привет"):
        a = MagicMock()
        a.name = author
        it = MagicMock()
        it.author = a
        it.message = message
        return it

    @pytest.mark.asyncio
    async def test_connect_creates_chat_and_normalizes(self, monkeypatch):
        fake = MagicMock()
        chat = self._fake_chat([self._fake_item("Вася", "привет мир")])
        fake.create.return_value = chat
        monkeypatch.setattr("pytchat.create", fake.create)

        l = YouTubeListener()
        received = []
        l.set_event_listener(ChatEventListener(on_message=received.append))
        await l.connect("https://www.youtube.com/watch?v=jfKfPfyJRdk")

        # pytchat.create receives the raw URL and interruptable=False.
        args, kwargs = fake.create.call_args
        assert args[0] == "https://www.youtube.com/watch?v=jfKfPfyJRdk"
        assert kwargs.get("interruptable") is False

        # Wait for the pump thread to deliver the message.
        for _ in range(200):
            if received:
                break
            await asyncio.sleep(0.01)
        assert len(received) >= 1
        msg = received[0]
        assert msg.user == "Вася"
        assert msg.message == "привет мир"
        assert msg.platform == "youtube"
        await l.disconnect()

    @pytest.mark.asyncio
    async def test_disconnect_terminates_chat(self, monkeypatch):
        fake = MagicMock()
        chat = self._fake_chat([])
        fake.create.return_value = chat
        monkeypatch.setattr("pytchat.create", fake.create)

        l = YouTubeListener()
        await l.connect("jfKfPfyJRdk")
        await l.disconnect()
        chat.terminate.assert_called_once()
        assert l.connected is False

    @pytest.mark.asyncio
    async def test_wait_disconnected_returns_after_disconnect(self, monkeypatch):
        fake = MagicMock()
        chat = self._fake_chat([])
        fake.create.return_value = chat
        monkeypatch.setattr("pytchat.create", fake.create)

        l = YouTubeListener()
        await l.connect("jfKfPfyJRdk")
        await l.disconnect()
        await asyncio.wait_for(l.wait_disconnected(), timeout=2.0)
