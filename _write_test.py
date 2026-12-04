#!/usr/bin/env python3
"""Write the chat listeners test file."""

content = r'''"""Unit tests for chat/listeners.py."""

import pytest
import sys
from pathlib import Path
from datetime import datetime, timezone
from importlib import util as importlib_util

_p = Path(__file__).parent.parent.parent / "src" / "voxforge" / "chat" / "listeners.py"
_s = importlib_util.spec_from_file_location("voxforge.chat.listeners", str(_p))
_m = importlib_util.module_from_spec(_s)
sys.modules["voxforge.chat.listeners"] = _m
_s.loader.exec_module(_m)

ChatMessage = _m.ChatMessage
ChatEventListener = _m.ChatEventListener
TwitchListener = _m.TwitchListener
YouTubeListener = _m.YouTubeListener
KickListener = _m.KickListener


class TestChatMessage:
    def test_default_fields(self):
        msg = ChatMessage(user="testuser", message="hello", timestamp=datetime.now(timezone.utc), platform="twitch")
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
        msg = ChatMessage(user="vipmod", message="stream!", timestamp=datetime.now(timezone.utc), platform="twitch",
            user_color="#FF0000", is_subscriber=True, is_vip=True, is_mod=True,
            badges=["subscriber/12"], channel="testchannel")
        assert msg.is_subscriber is True
        assert msg.is_vip is True
        assert msg.is_mod is True
        assert msg.user_color == "#FF0000"
        assert msg.badges == ["subscriber/12"]
        assert msg.channel == "testchannel"

    def test_platforms(self):
        for p in ("twitch", "youtube", "kick"):
            msg = ChatMessage(user="u", message="m", timestamp=datetime.now(timezone.utc), platform=p)
            assert msg.platform == p


class TestChatEventListener:
    def test_defaults(self):
        el = ChatEventListener()
        assert el.on_message is None
        assert el.on_disconnect is None
        assert el.on_connect is None

    def test_callbacks(self):
        called = []
        el = ChatEventListener(on_message=lambda m: called.append("msg"),
            on_connect=lambda: called.append("conn"),
            on_disconnect=lambda: called.append("disc"))
        el.on_message(ChatMessage(user="u", message="m", timestamp=datetime.now(timezone.utc), platform="twitch"))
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
    async def test_connect_sets_state(self):
        from unittest.mock import MagicMock, AsyncMock
        import sys
        mock_client = MagicMock()
        mock_client.command = MagicMock()
        mock_client.add_listener = MagicMock()
        mock_client.connect = AsyncMock()
        mock_identity = MagicMock()
        mock_cc = MagicMock(return_value=mock_client)
        # 'import tmi.py' requires both 'tmi' package and 'tmi.py' submodule
        tmi_pkg = type(sys)("tmi")
        tmi_pkg.__path__ = []
        tmi_pkg.__file__ = "<tmi>"
        ft = type(sys)("tmi.py")
        ft.Client = mock_cc
        ft.Identity = mock_identity
        tmi_pkg.py = ft
        sys.modules["tmi"] = tmi_pkg
        sys.modules["tmi.py"] = ft
        try:
            l = TwitchListener()
            await l.connect("testchannel")
            assert l._connected is True
            assert l._channel == "testchannel"
            mock_cc.assert_called_once()
            mock_identity.assert_called_once()
        finally:
            sys.modules.pop("tmi", None)
            sys.modules.pop("tmi.py", None)

    @pytest.mark.asyncio
    async def test_send_message_sends(self):
        from unittest.mock import MagicMock, AsyncMock
        import sys
        mock_client = MagicMock()
        mock_client.say = AsyncMock()
        ftmi = type(sys)("tmi")
        ftmi.Client = MagicMock()
        ftmi.Identity = MagicMock()
        sys.modules["tmi"] = ftmi
        try:
            l = TwitchListener()
            l._client = mock_client
            l._connected = True
            await l.send_message("hello")
            mock_client.say.assert_called_once_with("", "hello")
        finally:
            sys.modules.pop("tmi", None)

    @pytest.mark.asyncio
    async def test_disconnect_resets(self):
        from unittest.mock import MagicMock, AsyncMock
        import sys
        mock_client = MagicMock()
        mock_client.disconnect = AsyncMock()
        ftmi = type(sys)("tmi")
        ftmi.Client = MagicMock()
        ftmi.Identity = MagicMock()
        sys.modules["tmi"] = ftmi
        try:
            l = TwitchListener()
            l._client = mock_client
            l._connected = True
            await l.disconnect()
            assert l._connected is False
            mock_client.disconnect.assert_called_once()
        finally:
            sys.modules.pop("tmi", None)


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
'''

import pathlib
pathlib.Path(r'C:\Users\Swellzyo\Documents\VoxForge\tests\unit\test_chat_listeners.py').write_text(content)
print(f"OK {len(content)} bytes")
