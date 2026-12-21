"""Chat listener base + Twitch implementation."""

from __future__ import annotations

import asyncio
import os
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional, Callable
from datetime import datetime, timezone

from lindoma.core.logger import get_logger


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


def _twitch_connect_error(exc: BaseException) -> RuntimeError | None:
    """G5: classify a Twitch connect error into fatal vs. transient.

    Returns a ``RuntimeError`` (fatal - the supervisor must NOT reconnect) for
    auth/permission/config failures, or ``None`` for transient errors (network
    timeout/DNS/refused, HTTP 5xx) that the supervisor should retry with
    backoff. twitchio raises ``HTTPException`` (carrying ``.status``) for any
    HTTP >= 400 and ``InvalidTokenException`` (a subclass) for bad tokens;
    network failures carry no ``.status``.
    """
    status = getattr(exc, "status", None)
    log = get_logger("chat")
    if status == 401:
        log.log(
            "connect_failed",
            level="error",
            platform="twitch",
            error_type="auth",
            fatal=True,
        )
        return RuntimeError(
            "Токен Twitch недействителен или истёк — обнови его: setup_twitch(.bat)"
        )
    if status == 403:
        log.log(
            "connect_failed",
            level="error",
            platform="twitch",
            error_type="forbidden",
            fatal=True,
        )
        return RuntimeError(
            "Twitch отказал в доступе (403) — проверь права и scopes токена канала"
        )
    if status is not None and status >= 500:
        log.log(
            "connect_failed",
            level="warning",
            platform="twitch",
            error_type="server",
            status=status,
            fatal=False,
        )
        return None  # transient server error — reconnect
    if status is not None:
        log.log(
            "connect_failed",
            level="error",
            platform="twitch",
            error_type="api",
            status=status,
            fatal=True,
        )
        return RuntimeError(f"Twitch API error {status}: {exc}")
    log.log(
        "connect_failed",
        level="warning",
        platform="twitch",
        error_type="network",
        fatal=False,
    )
    return None  # network error (no status) — reconnect


class TwitchListener(BaseChatListener):
    """Twitch chat listener via EventSub websocket (twitchio 3.x).

    Credentials are NEVER hardcoded — they are read from the environment
    or a ``.env`` file (see ``.env.example`` and README):
    ``LINDOMA_TWITCH_CLIENT_ID`` and ``LINDOMA_TWITCH_TOKEN`` (user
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
        self._disconnected: asyncio.Event | None = None
        self._fatal_disconnect_reason: str | None = None  # G5: mid-stream fatal cause

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def fatal_disconnect_reason(self) -> str | None:
        """G5: set when a mid-stream subscription revocation (expired token)
        forces a fatal disconnect; the supervisor stops instead of reconnecting."""
        return self._fatal_disconnect_reason

    def _resolve_credentials(self) -> tuple[str, str]:
        if self._client_id or self._token:
            return ((self._client_id or "").strip(),
                    (self._token or "").removeprefix("oauth:").strip())
        from lindoma.core.twitch_auth import get_valid_token

        auth = get_valid_token()
        if not auth.ok:
            if auth.status == "reauth_required":
                self._fatal_disconnect_reason = "Требуется повторная авторизация Twitch"
                raise RuntimeError("Требуется повторная авторизация Twitch")
            raise RuntimeError(
                "Twitch credentials missing: set LINDOMA_TWITCH_CLIENT_ID and "
                "LINDOMA_TWITCH_TOKEN (user access token, scope user:read:chat) "
                "in .env or the environment — see README."
            )
        return auth.client_id or "", (auth.token or "").removeprefix("oauth:").strip()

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
        self._fatal_disconnect_reason = None  # G5: fresh connect, no stale fatal reason
        self._disconnected = asyncio.Event()
        self._client = twitchio.Client(client_id=client_id)
        # User access token is installed as the client's app token; login()
        # validates nothing itself when a token is passed, so do it here.
        await self._client.login(token=access_token, load_tokens=False, save_tokens=False)

        try:
            validated = await self._client.http.validate_token(access_token)
        except Exception as exc:
            fatal = _twitch_connect_error(exc)
            if fatal is not None:
                raise fatal from exc
            raise
        reader_id = validated.user_id
        if not reader_id:
            raise RuntimeError("LINDOMA_TWITCH_TOKEN is not a user access token.")

        try:
            users = await self._client.fetch_users(logins=[self._channel])
        except Exception as exc:
            fatal = _twitch_connect_error(exc)
            if fatal is not None:
                raise fatal from exc
            raise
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
        async def event_websocket_closed(_event):
            self._connected = False
            if self._disconnected is not None:
                self._disconnected.set()
            if self._listener is not None and self._listener.on_disconnect:
                self._listener.on_disconnect()

        @self._client.listen()
        async def event_subscription_revoked(_event):
            # G5: for our single chat subscription Twitch signals an expired
            # token mid-stream as a subscription revocation (the lib then closes
            # the websocket because no subscriptions remain). Surface it as a
            # fatal disconnect so the supervisor stops with a clear status
            # instead of reconnecting into a 401 loop.
            self._connected = False
            self._fatal_disconnect_reason = (
                "Подписка на чат отозвана — вероятно, истёк токен. "
                "Обнови токен: setup_twitch(.bat)"
            )
            if self._disconnected is not None:
                self._disconnected.set()
            if self._listener is not None and self._listener.on_disconnect:
                self._listener.on_disconnect()

        try:
            await self._client.subscribe_websocket(
                ChatMessageSubscription(
                    broadcaster_user_id=broadcaster_id,
                    user_id=reader_id,
                ),
                token_for=reader_id,
            )
        except Exception as exc:
            fatal = _twitch_connect_error(exc)
            if fatal is not None:
                raise fatal from exc
            raise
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
    """YouTube Live chat listener on top of ``pytchat``.

    ``pytchat`` is a synchronous polling client: :func:`pytchat.create`
    returns a :class:`pytchat.core.LiveChat` whose :meth:`get` performs a
    blocking HTTP poll and returns the *new* :class:`Chat` items since the
    last call (it also extracts the video id from a full URL). This listener
    therefore runs a daemon pump thread that calls ``get()`` in a loop and
    normalises every item into a :class:`ChatMessage` (``platform="youtube"``),
    dispatching it to the registered :class:`ChatEventListener` — the same
    contract :class:`TwitchListener` fulfils from its twitchio websocket.

    The controller calls :meth:`connect` / :meth:`disconnect` /
    :meth:`wait_disconnected` from its own asyncio loop (a worker thread), so
    ``pytchat.create`` is built with ``interruptable=False`` (its default
    ``signal.signal(SIGINT)`` only works on the main thread) and the disconnect
    event is marshalled back onto the controller loop with
    ``call_soon_threadsafe`` (mirroring :class:`TwitchListener`).
    """

    def __init__(self):
        self._channel = ""
        self._listener = ChatEventListener()
        self._connected = False
        self._chat = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._disconnected: Optional[asyncio.Event] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        # M2: why the chat died, surfaced as a clear status instead of an
        # endless reconnect loop into a finished stream / broken ID.
        self._fatal_reason: Optional[str] = None

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def fatal_disconnect_reason(self) -> Optional[str]:
        """M2: non-None once the chat is dead for good (stream over / bad ID)."""
        return self._fatal_reason

    async def connect(self, channel: str, video_id: Optional[str] = None):
        """Start polling the live chat of ``video_id`` (or ``channel`` URL)."""
        import pytchat

        target = (video_id or channel or "").strip()
        self._channel = target
        self._disconnected = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        self._stop.clear()
        # interruptable=False: pytchat's default installs a SIGINT handler,
        # which raises outside the main thread — and the controller connects
        # from its worker thread.
        self._chat = pytchat.create(target, interruptable=False)
        self._connected = True
        self._thread = threading.Thread(
            target=self._pump, name="lindoma-youtube-chat", daemon=True
        )
        self._thread.start()
        if self._listener.on_connect:
            self._listener.on_connect()

    def _pump(self) -> None:
        """Poll ``pytchat`` for new messages until stopped or the chat dies."""
        while not self._stop.is_set():
            chat = self._chat
            if chat is None or not chat.is_alive():
                self._fatal_reason = (
                    "YouTube-чат недоступен: стрим завершён или ID битый"
                )
                break
            try:
                chatdata = chat.get()
            except Exception as exc:
                self._fatal_reason = f"YouTube-чат: ошибка опроса: {type(exc).__name__}"
                break
            # pytchat.get() returns a Chatdata wrapper whose .items holds the
            # new Chat objects; fall back to the object itself for list-like
            # fakes / None.
            items = getattr(chatdata, "items", chatdata) or []
            for item in items:
                self._dispatch(item)
            self._stop.wait(0.5)
        self._connected = False
        self._set_disconnected()

    def _dispatch(self, item) -> None:
        text = (getattr(item, "message", "") or "").strip()
        if not text:
            return
        author = getattr(item, "author", None)
        user = (getattr(author, "name", "") or "").strip() or "?"
        msg = ChatMessage(
            user=user,
            message=text,
            timestamp=datetime.now(timezone.utc),
            platform="youtube",
            channel=self._channel,
        )
        if self._listener.on_message:
            self._listener.on_message(msg)

    def _set_disconnected(self) -> None:
        ev = self._disconnected
        if ev is None:
            return
        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(ev.set)
                return
            except RuntimeError:
                pass
        ev.set()

    async def wait_disconnected(self):
        """Block until the chat poll ends (stream over or disconnect())."""
        if self._disconnected is None:
            self._disconnected = asyncio.Event()
        await self._disconnected.wait()

    async def disconnect(self):
        self._stop.set()
        self._connected = False
        chat = self._chat
        if chat is not None:
            try:
                chat.terminate()
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            await asyncio.to_thread(thread.join, 3.0)
        self._set_disconnected()
        if self._listener.on_disconnect:
            self._listener.on_disconnect()

    async def send_message(self, message: str):
        # YouTube live-chat writing needs an OAuth-scoped API client; reading
        # is the only direction this step implements.
        pass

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
