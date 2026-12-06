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
    """Twitch chat listener using twitchio."""

    def __init__(self):
        self._client = None
        self._channel = ""
        self._listener = ChatEventListener()
        self._connected = False

    async def connect(self, channel: str, username: str = "voxforge_bot", oauth: str = "xoauth:xxxxxx"):
        """Connect to Twitch IRC via twitchio.

        Minimal integration: normalizes events into ChatMessage.
        Full badge/mod/sub mapping polish — later step.
        """
        import twitchio

        self._channel = channel.lower()
        token = oauth if oauth.lower().startswith("oauth:") else f"oauth:{oauth}"
        self._client = twitchio.Client(token=token, initial_channels=[self._channel])

        @self._client.listen()
        async def event_message(message):
            tags = getattr(message, "tags", None) or {}
            get = tags.get if hasattr(tags, "get") else (lambda key, default=None: default)
            msg = ChatMessage(
                user=getattr(getattr(message, "author", None), "name", ""),
                message=getattr(message, "content", ""),
                timestamp=datetime.utcnow(),
                platform="twitch",
                user_color=get("color"),
                is_subscriber=get("subscriber", "0") == "1",
                is_vip=get("vip", "0") == "1",
                is_mod=get("mod", "0") == "1",
                badges=[b for b in str(get("badges", "")).split(",") if b],
                channel=self._channel,
            )
            if self._listener.on_message:
                self._listener.on_message(msg)

        @self._client.listen()
        async def event_ready():
            await self._on_connect(None)

        await self._client.start()
        self._connected = True

    async def _on_connect(self, data):
        self._connected = True
        if self._listener.on_connect:
            self._listener.on_connect()

    async def disconnect(self):
        if self._client:
            await self._client.close()
            self._connected = False
        if self._listener.on_disconnect:
            self._listener.on_disconnect()

    async def send_message(self, message: str):
        # twitchio v3 sends via the message context (ctx.send), not the
        # client — real send support lands with the message-pump step.
        pass

    def set_event_listener(self, listener: ChatEventListener):
        self._listener = listener


class YouTubeListener(BaseChatListener):
    """YouTube Live chat listener."""

    def __init__(self):
        self._channel = ""
        self._listener = ChatEventListener()
        self._connected = False

    async def connect(self, channel: str, video_id: Optional[str] = None):
        """Connect to YouTube Live chat via pytchat.

        Minimal stub: pytchat needs the live-stream video id, so ``channel``
        is kept for API compatibility but ``video_id`` wins. The blocking
        message pump (pytchat is synchronous) is wired in a later step.
        """
        import pytchat

        self._channel = channel
        self._chat = pytchat.create(video_id or channel)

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
