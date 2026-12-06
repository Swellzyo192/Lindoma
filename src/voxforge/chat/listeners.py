"""Chat listener base + Twitch implementation."""

from __future__ import annotations

import asyncio
import os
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


def clamp_text(text: str, limit: int = 200) -> str:
    """Normalize chat text: collapse whitespace, truncate to ``limit`` chars."""
    text = " ".join(text.split())
    return text[:limit]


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
    """Twitch chat listener via EventSub websocket (twitchio 3.x).

    Credentials are NEVER hardcoded — they are read from the environment
    or a ``.env`` file (see ``.env.example`` and README):
    ``VOXFORGE_TWITCH_CLIENT_ID`` and ``VOXFORGE_TWITCH_TOKEN`` (user
    access token with the ``user:read:chat`` scope). Anonymous chat
    reading is not possible with twitchio 3.x: EventSub subscriptions
    over websocket require a user access token.
    """

    def __init__(self, client_id: str | None = None, token: str | None = None):
        self._client_id = client_id
        self._token = token
        self._client = None
        self._channel = ""
        self._listener = ChatEventListener()
        self._connected = False
        self._disconnected: Optional[asyncio.Event] = None

    @property
    def connected(self) -> bool:
        return self._connected

    def _resolve_credentials(self) -> tuple[str, str]:
        from voxforge.core.env import load_env_file

        load_env_file()
        client_id = (self._client_id or os.environ.get("VOXFORGE_TWITCH_CLIENT_ID", "")).strip()
        token = (self._token or os.environ.get("VOXFORGE_TWITCH_TOKEN", "")).strip()
        token = token.removeprefix("oauth:").strip()
        if not client_id or not token:
            raise RuntimeError(
                "Twitch credentials missing: set VOXFORGE_TWITCH_CLIENT_ID and "
                "VOXFORGE_TWITCH_TOKEN (user access token, scope user:read:chat) "
                "in .env or the environment — see README."
            )
        return client_id, token

    async def connect(self, channel: str):
        """Subscribe to a channel's chat via EventSub websocket (non-blocking).

        Messages arrive through ``self._listener.on_message`` as normalized
        ``ChatMessage`` objects. twitchio reconnects transient websocket
        drops on its own; a permanent close fires ``event_websocket_closed``
        -> ``on_disconnect`` callback and sets ``wait_disconnected()``.
        """
        import twitchio
        from twitchio.eventsub import ChatMessageSubscription

        client_id, access_token = self._resolve_credentials()

        self._channel = channel.lower().lstrip("#")
        self._disconnected = asyncio.Event()
        self._client = twitchio.Client(client_id=client_id)
        # User access token is installed as the client's app token; login()
        # validates nothing itself when a token is passed, so do it here.
        await self._client.login(token=access_token, load_tokens=False, save_tokens=False)

        try:
            validated = await self._client.http.validate_token(access_token)
        except Exception as exc:
            raise RuntimeError(f"VOXFORGE_TWITCH_TOKEN rejected by Twitch: {exc}") from exc
        reader_id = validated.user_id
        if not reader_id:
            raise RuntimeError("VOXFORGE_TWITCH_TOKEN is not a user access token.")

        try:
            users = await self._client.fetch_users(logins=[self._channel])
        except Exception as exc:
            raise RuntimeError(f"Cannot resolve Twitch channel '{self._channel}': {exc}") from exc
        if not users:
            raise RuntimeError(f"Twitch channel not found: {self._channel}")
        broadcaster_id = users[0].id

        # twitchio maps subscription_type "channel.chat.message" to event
        # name "message" (Websocket._process_notification + _SUB_MAPPING),
        # so the listener function MUST be named event_message.
        @self._client.listen()
        async def event_message(event):
            text = (getattr(event, "text", "") or "").strip()
            if not text:
                return
            badges = getattr(event, "badges", None) or []
            chatter = getattr(event, "chatter", None)
            user = (
                getattr(chatter, "display_name", None)
                or getattr(chatter, "name", None)
                or "?"
            )
            colour = getattr(event, "colour", None)
            msg = ChatMessage(
                user=user,
                message=text,
                timestamp=datetime.utcnow(),
                platform="twitch",
                user_color=str(colour) if colour else None,
                is_mod=any(getattr(b, "set_id", "") == "moderator" for b in badges),
                badges=[b.set_id for b in badges if getattr(b, "set_id", "")],
                channel=self._channel,
            )
            if self._listener.on_message:
                self._listener.on_message(msg)

        @self._client.listen()
        async def event_websocket_closed(event):
            self._connected = False
            if self._disconnected is not None:
                self._disconnected.set()
            if self._listener.on_disconnect:
                self._listener.on_disconnect()

        await self._client.subscribe_websocket(
            ChatMessageSubscription(
                broadcaster_user_id=broadcaster_id,
                user_id=reader_id,
            ),
            token_for=reader_id,
        )
        self._connected = True
        if self._listener.on_connect:
            self._listener.on_connect()

    async def wait_disconnected(self):
        """Block until the websocket permanently closes (or disconnect())."""
        if self._disconnected is None:
            self._disconnected = asyncio.Event()
        await self._disconnected.wait()

    async def disconnect(self):
        self._connected = False
        if self._disconnected is not None:
            self._disconnected.set()
        if self._client:
            await self._client.close()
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
