"""Chat listener base + Twitch implementation."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional, Callable
from datetime import datetime


@dataclass
class ChatMessage:
    """Normalized chat message from any platform."""
    user: str
    message: str
    timestamp: datetime
    platform: str  # "twitch", "youtube", "kick"
    user_color: Optional[str] = None
    is_subscriber: bool = False
    is_vip: bool = False
    is_mod: bool = False
    is_founder: bool = False
    badges: list[str] = field(default_factory=list)
    channel: str = ""


@dataclass
class ChatEventListener:
    """Callback container for chat events."""
    on_message: Optional[Callable[[ChatMessage], None]] = None
    on_disconnect: Optional[Callable[[], None]] = None
    on_connect: Optional[Callable[[], None]] = None


class BaseChatListener(ABC):
    """Abstract base for chat platform listeners."""

    @abstractmethod
    async def connect(self, channel: str):
        """Connect to a channel's chat."""
        ...

    @abstractmethod
    async def disconnect(self):
        """Disconnect from chat."""
        ...

    @abstractmethod
    async def send_message(self, message: str):
        """Send a message back to chat (if supported)."""
        ...

    @abstractmethod
    def set_event_listener(self, listener: ChatEventListener):
        """Set callbacks for chat events."""
        ...


class TwitchListener(BaseChatListener):
    """Twitch chat listener using tmi.py."""

    def __init__(self):
        self._client = None
        self._channel = ""
        self._listener = ChatEventListener()
        self._connected = False

    async def connect(self, channel: str, username: str = "voxforge_bot", oauth: str = "xoauth:xxxxxx"):
        """Connect to Twitch IRC."""
        import tmi.py

        self._channel = channel.lower()
        self._client = tmi.py.Client(
            username=username,
            identity=tmi.py.Identity(username=username, password=oauth),
            channels=[self._channel]
        )

        @self._client.command("message")
        async def on_message(ctx):
            msg = ChatMessage(
                user=ctx["tags"]["username"],
                message=ctx["message"],
                timestamp=datetime.utcnow(),
                platform="twitch",
                user_color=ctx["tags"].get("color"),
                is_subscriber=ctx["tags"].get("subscriber", "0") == "1",
                is_vip=ctx["tags"].get("vip", "0") == "1",
                is_mod=ctx["tags"].get("mod", "0") == "1",
                badges=ctx["tags"].get("badges", "").split(","),
                channel=self._channel,
            )
            if self._listener.on_message:
                self._listener.on_message(msg)

        self._client.add_listener(self._on_connect)
        await self._client.connect()
        self._connected = True

    async def _on_connect(self, data):
        self._connected = True
        if self._listener.on_connect:
            self._listener.on_connect()

    async def disconnect(self):
        if self._client:
            await self._client.disconnect()
            self._connected = False
        if self._listener.on_disconnect:
            self._listener.on_disconnect()

    async def send_message(self, message: str):
        if self._client and self._connected:
            await self._client.say(self._channel, message)

    def set_event_listener(self, listener: ChatEventListener):
        self._listener = listener


class YouTubeListener(BaseChatListener):
    """YouTube Live chat listener."""

    def __init__(self):
        self._channel = ""
        self._listener = ChatEventListener()
        self._connected = False

    async def connect(self, channel: str):
        """Connect to YouTube Live chat."""
        from youtube_chat import YouTubeChat
        import asyncio

        self._channel = channel
        yt = YouTubeChat(channel)
        self._chat = yt

        async for comment in yt.get_comments():
            msg = ChatMessage(
                user=comment.author,
                message=comment.text,
                timestamp=datetime.utcnow(),
                platform="youtube",
                channel=self._channel,
            )
            if self._listener.on_message:
                self._listener.on_message(msg)

    async def disconnect(self):
        self._connected = False

    async def send_message(self, message: str):
        pass  # YouTube requires different auth

    def set_event_listener(self, listener: ChatEventListener):
        self._listener = listener


class KickListener(BaseChatListener):
    """Kick.chat WebSocket listener."""

    def __init__(self):
        self._channel = ""
        self._listener = ChatEventListener()
        self._connected = False
        self._ws = None

    async def connect(self, channel: str):
        """Connect to Kick chat via WebSocket."""
        import websockets
        import json

        self._channel = channel
        self._ws = await websockets.connect("wss://ws.kick.com")
        
        await self._ws.send(json.dumps({
            "type": "subscribe",
            "identifier": f"RoomChannel,{self._channel}",
            "params": {"room_id": self._room_id(channel)}
        }))
        self._connected = True

        async for message in self._ws:
            data = json.loads(message)
            if data.get("type") == "message":
                msg = ChatMessage(
                    user=data["sender"]["username"],
                    message=data["content"],
                    timestamp=datetime.utcnow(),
                    platform="kick",
                    channel=self._channel,
                )
                if self._listener.on_message:
                    self._listener.on_message(msg)

    def _room_id(self, channel: str) -> int:
        # In reality, you'd fetch this from the Kick API
        return hash(channel) % 100000

    async def disconnect(self):
        if self._ws:
            await self._ws.close()
        self._connected = False

    async def send_message(self, message: str):
        pass

    def set_event_listener(self, listener: ChatEventListener):
        self._listener = listener
