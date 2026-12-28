"""Chat listener base + Twitch implementation."""

from __future__ import annotations

import asyncio
import contextlib
import math
import threading
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timezone
from http import HTTPStatus
from typing import TYPE_CHECKING, cast

from lindoma.chat.twitch_session import (
    SessionFailure,
    TwitchSessionError,
    normalize_twitch_channel,
)
from lindoma.chat.youtube_target import youtube_video_id
from lindoma.chat.youtube_text import YouTubeTextProcessor
from lindoma.core.language import tr
from lindoma.core.logger import get_logger
from lindoma.core.text_limits import DEFAULT_TEXT_LIMIT

if TYPE_CHECKING:
    import twitchio
    from pytchat.core.pytchat import PytchatCore

_SERVER_ERROR = 500
_EARLY_LIMIT = 1024


@dataclass
class ChatMessage:
    """Normalized chat message from any platform."""

    user: str
    message: str
    timestamp: datetime
    platform: str
    user_color: str | None = None
    is_subscriber: bool = False
    is_vip: bool = False
    is_mod: bool = False
    is_founder: bool = False
    badges: list[str] = field(default_factory=list)
    channel: str = ""


def clamp_text(text: str, limit: int = DEFAULT_TEXT_LIMIT) -> str:
    """Normalize chat text: collapse whitespace, truncate to ``limit`` chars."""
    text = " ".join(text.split())
    return text[:limit]


@dataclass
class ChatEventListener:
    """Callback container for chat events."""

    on_message: Callable[[ChatMessage], None] | None = None
    on_disconnect: Callable[[], None] | None = None
    on_connect: Callable[[], None] | None = None


def _deliver(listener: ChatEventListener, message: ChatMessage) -> None:
    """Hand over one message; a handler failure costs that message, not the chat."""
    if listener.on_message is None:
        return
    try:
        listener.on_message(message)
    except Exception:
        get_logger("chat").log("chat_handler_failed", level="error", platform=message.platform)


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


def _http_status(exc: BaseException) -> int | None:
    # TwitchIO answers a 401 by refreshing from its empty token store and fails with IndexError;
    # the rejection stays in the context.
    source = exc.__context__ if isinstance(exc, IndexError) else exc
    status = getattr(source, "status", None)
    return status if isinstance(status, int) else None


def _rejection(status: int) -> TwitchSessionError:
    if status == HTTPStatus.UNAUTHORIZED:
        return TwitchSessionError(
            SessionFailure.AUTH,
            tr(
                "Вход в Twitch недействителен или истёк — войдите заново.",
                "The Twitch sign-in is invalid or expired. Sign in again.",
            ),
        )
    if status == HTTPStatus.FORBIDDEN:
        return TwitchSessionError(
            SessionFailure.FORBIDDEN,
            tr(
                "Twitch отказал в доступе (403) — войдите заново.",
                "Twitch refused the access (403). Sign in again.",
            ),
        )
    return TwitchSessionError(SessionFailure.API, f"Twitch API error {status}")


def _twitch_connect_error(exc: BaseException, stage: str) -> TwitchSessionError | None:
    """Return the error that ends the session, or ``None`` when a retry can help."""
    status = _http_status(exc)
    if isinstance(exc, TwitchSessionError):
        error = exc
    elif status is None or status == HTTPStatus.TOO_MANY_REQUESTS or status >= _SERVER_ERROR:
        error = None
    else:
        error = _rejection(status)
    get_logger("chat").log(
        "connect_failed",
        level="error" if error else "warning",
        platform="twitch",
        stage=stage,
        error_type=error.code if error else "network",
        status=status,
        fatal=error is not None,
    )
    return error


def _revocation_reason(event: object) -> str:
    reason = getattr(getattr(event, "status", None), "value", None)
    explanations = {
        "authorization_revoked": tr(
            "доступ Twitch отозван, нужна повторная авторизация",
            "the access is revoked, sign in again",
        ),
        "user_removed": tr(
            "учётная запись Twitch больше недоступна", "the Twitch account is no longer available"
        ),
        "version_removed": tr(
            "версия подписки больше не поддерживается",
            "the subscription version is no longer supported",
        ),
    }
    detail = explanations.get(
        str(reason), tr("проверьте настройки Twitch", "check the Twitch settings")
    )
    return tr(
        f"Подписка на чат отозвана — {detail}.", f"The chat subscription is revoked: {detail}."
    )


class TwitchListener(BaseChatListener):
    """Twitch chat listener via EventSub websocket (twitchio 3.x).

    Credentials are read from explicit environment or platform-specific
    profile storage (see README):
    ``LINDOMA_TWITCH_CLIENT_ID`` and ``LINDOMA_TWITCH_TOKEN`` (user
    access token with the ``user:read:chat`` scope). Anonymous chat
    reading is not possible with twitchio 3.x: EventSub subscriptions
    over websocket require a user access token.
    """

    VALIDATE_INTERVAL = 55 * 60  # Twitch requires validation at least hourly.

    def __init__(self, client_id: str | None = None, token: str | None = None):
        self._client_id = client_id
        self._token = token
        self._client = None
        self._validation_task: asyncio.Task | None = None
        self._channel = ""
        self._stage = "login"
        self._listener = ChatEventListener()
        self._connected = False
        # Messages that overtook the confirmation of the subscription.
        self._early: deque[ChatMessage] | None = None
        self._disconnected: asyncio.Event | None = None
        self._fatal_disconnect_reason: str | None = None

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def fatal_disconnect_reason(self) -> str | None:
        """Explain a revoked subscription so the supervisor stops instead of retrying."""
        return self._fatal_disconnect_reason

    def _resolve_credentials(self, rejected_token: str | None = None) -> tuple[str, str]:
        if self._client_id or self._token:
            if rejected_token is not None:
                raise _rejection(HTTPStatus.UNAUTHORIZED)
            return (
                (self._client_id or "").strip(),
                (self._token or "").strip().removeprefix("oauth:").strip(),
            )
        from lindoma.core.twitch_auth import get_valid_token

        auth = get_valid_token(rejected_token=rejected_token)
        if not auth.ok:
            if auth.status == "temporary":
                raise ConnectionError(
                    auth.error
                    or tr(
                        "Авторизация Twitch временно недоступна",
                        "The Twitch sign-in is temporarily unavailable",
                    )
                )
            if auth.status == "config_error":
                raise TwitchSessionError(
                    SessionFailure.STORAGE,
                    auth.error or tr("Ошибка настроек Twitch", "Twitch settings error"),
                )
            if auth.status == "reauth_required":
                raise TwitchSessionError(
                    SessionFailure.AUTH,
                    tr(
                        "Требуется повторная авторизация Twitch: войдите заново.",
                        "Sign in to Twitch again.",
                    ),
                )
            raise TwitchSessionError(
                SessionFailure.NOT_CONFIGURED,
                "Twitch credentials missing: set LINDOMA_TWITCH_CLIENT_ID and "
                "LINDOMA_TWITCH_TOKEN (user access token, scope user:read:chat) "
                "in the environment or configure the active profile — see README.",
            )
        return auth.client_id or "", (auth.token or "").removeprefix("oauth:").strip()

    async def connect(self, channel: str):
        """Subscribe to a channel's chat via EventSub websocket (non-blocking).

        Messages arrive through ``self._listener.on_message`` as normalized
        ``ChatMessage`` objects. twitchio reconnects transient websocket
        drops on its own; a permanent close fires ``event_websocket_closed``
        -> ``on_disconnect`` callback and sets ``wait_disconnected()``.
        """
        channel = normalize_twitch_channel(channel)
        client_id, access_token = await asyncio.to_thread(self._resolve_credentials)
        for attempt in range(2):
            try:
                await self._connect_once(channel, client_id, access_token)
                return
            except asyncio.CancelledError:
                await self._close_client()
                raise
            except Exception as exc:
                await self._close_client()
                revoked = self._fatal_disconnect_reason
                failure = TwitchSessionError(SessionFailure.REVOKED, revoked) if revoked else exc
                if attempt == 0 and _http_status(failure) == HTTPStatus.UNAUTHORIZED:
                    client_id, access_token = await asyncio.to_thread(
                        self._resolve_credentials, access_token
                    )
                    continue
                fatal = _twitch_connect_error(failure, self._stage)
                if fatal is not None:
                    raise fatal from None
                raise ConnectionError(
                    tr(
                        "Соединение с Twitch временно недоступно.",
                        "Twitch is temporarily unavailable.",
                    )
                ) from None

    async def _close_client(self) -> None:
        # Detach first: late callbacks, including those caused by close(), must not change a new
        # session.
        self._connected = False
        self._early = None
        client, self._client = self._client, None
        task, self._validation_task = self._validation_task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if client is not None:
            with contextlib.suppress(Exception):
                await client.close()

    @staticmethod
    async def _validate_access(client_id: str, access_token: str):
        # TwitchIO may try its own refresh on a 401; Lindoma alone rotates the refresh token.
        from twitchio.authentication.oauth import OAuth

        oauth = OAuth(client_id=client_id)
        try:
            result = await asyncio.wait_for(oauth.validate_token(access_token), timeout=15)
        finally:
            await oauth.close()
        if not result.user_id:
            raise TwitchSessionError(
                SessionFailure.AUTH, "LINDOMA_TWITCH_TOKEN is not a user access token."
            )
        if result.client_id != client_id or "user:read:chat" not in {str(x) for x in result.scopes}:
            raise TwitchSessionError(
                SessionFailure.AUTH,
                tr(
                    "Токен Twitch не соответствует приложению или правам чата.",
                    "The Twitch token does not fit the application or the chat permissions.",
                ),
            )
        return result

    def _validation_delay(self, validated) -> float:
        ttl = getattr(validated, "expires_in", None)
        if isinstance(ttl, int) and not isinstance(ttl, bool) and ttl > 0:
            return min(self.VALIDATE_INTERVAL, ttl + 1)
        return self.VALIDATE_INTERVAL

    async def _validate_session(self, client, client_id: str, access_token: str, validated) -> None:
        """Validate this exact session hourly; the supervisor owns reconnection."""
        disconnected = self._disconnected
        reader_id = validated.user_id
        while self._client is client and self._connected:
            try:
                await asyncio.wait_for(disconnected.wait(), self._validation_delay(validated))
                return
            except TimeoutError:
                pass
            if self._client is not client or not self._connected:
                return
            reason = None
            try:
                validated = await self._validate_access(client_id, access_token)
                if validated.user_id != reader_id:
                    reason = tr(
                        "Учётная запись Twitch изменилась: подключитесь заново.",
                        "The Twitch account has changed. Connect again.",
                    )
                else:
                    continue
            except Exception as exc:
                if getattr(exc, "status", None) == 401:
                    self._connected = False
                    try:
                        await asyncio.to_thread(self._resolve_credentials, access_token)
                    except ConnectionError:
                        pass  # temporary: let the supervisor retry
                    except RuntimeError as err:
                        reason = str(err)  # sanitized by _resolve_credentials
                else:
                    fatal = _twitch_connect_error(exc, self._stage)
                    reason = str(fatal) if fatal is not None else None
            if self._client is client and not disconnected.is_set():
                self._connected = False
                self._fatal_disconnect_reason = reason
                await self._close_client()
                if self._disconnected is disconnected and not disconnected.is_set():
                    disconnected.set()
                    if self._listener.on_disconnect:
                        self._listener.on_disconnect()
            return

    def _chat_message(self, event: object) -> ChatMessage | None:
        text = (getattr(event, "text", "") or "").strip()
        if not text:
            return None
        badges = getattr(event, "badges", None) or []
        chatter = getattr(event, "chatter", None)
        user = getattr(chatter, "display_name", None) or getattr(chatter, "name", None) or "?"
        colour = getattr(event, "colour", None)
        return ChatMessage(
            user=user,
            message=text,
            timestamp=datetime.now(UTC),
            platform="twitch",
            user_color=str(colour) if colour else None,
            is_mod=any(getattr(b, "set_id", "") == "moderator" for b in badges),
            badges=[b.set_id for b in badges if getattr(b, "set_id", "")],
            channel=self._channel,
        )

    def _receive(self, event: object) -> None:
        message = self._chat_message(event)
        if message is None:
            return
        if self._early is not None:
            self._early.append(message)
        elif self._connected:
            _deliver(self._listener, message)

    def _end_session(self, reason: str | None = None) -> None:
        self._connected = False
        # The socket closes after a revocation; that must not erase the reason.
        self._fatal_disconnect_reason = reason or self._fatal_disconnect_reason
        if self._disconnected is not None:
            self._disconnected.set()
        if self._listener.on_disconnect:
            self._listener.on_disconnect()

    def _register_events(self, client: twitchio.Client) -> None:
        # TwitchIO dispatches channel.chat.message only to a listener named event_message.
        @client.listen()
        async def event_message(event: object) -> None:
            if self._client is client:
                self._receive(event)

        @client.listen()
        async def event_websocket_closed(_event):
            if self._client is client:
                self._end_session()

        @client.listen()
        async def event_subscription_revoked(event: object) -> None:
            if self._client is client:
                self._end_session(_revocation_reason(event))

    async def _connect_once(self, channel: str, client_id: str, access_token: str):
        import twitchio
        from twitchio.eventsub import ChatMessageSubscription

        await self._close_client()
        self._channel = channel
        self._stage = "login"
        self._fatal_disconnect_reason = None
        self._disconnected = asyncio.Event()
        self._client = client = twitchio.Client(client_id=client_id)
        # login() does not validate a passed token.
        await self._client.login(token=access_token, load_tokens=False, save_tokens=False)

        self._stage = "validate"
        validated = await self._validate_access(client_id, access_token)
        reader_id = validated.user_id

        self._stage = "channel"
        users = await self._client.fetch_users(logins=[self._channel])
        if not users:
            raise TwitchSessionError(
                SessionFailure.CHANNEL_NOT_FOUND,
                tr("Канал Twitch не найден.", "The Twitch channel is not found."),
            )
        broadcaster_id = users[0].id

        self._stage = "subscribe"
        self._early = deque(maxlen=_EARLY_LIMIT)
        self._register_events(client)
        subscription = await self._client.subscribe_websocket(
            ChatMessageSubscription(
                broadcaster_user_id=broadcaster_id,
                user_id=reader_id,
            ),
            token_for=reader_id,
        )
        if subscription is None:
            # TwitchIO returns None on a 409 and registers no subscription.
            raise TwitchSessionError(
                SessionFailure.CONFLICT,
                tr(
                    "Подписка на чат Twitch уже занята. Закройте другое подключение и повторите.",
                    "The chat subscription is already in use. Close the other one and retry.",
                ),
            )
        if self._disconnected.is_set():
            raise ConnectionError(
                tr(
                    "Twitch отключился во время подписки.",
                    "Twitch disconnected during the subscription.",
                )
            )
        self._connected = True
        self._validation_task = asyncio.create_task(
            self._validate_session(client, client_id, access_token, validated),
            name="lindoma-twitch-validate",
        )
        if self._listener.on_connect:
            self._listener.on_connect()
        # No await up to here, so later messages cannot overtake the early ones.
        early, self._early = self._early, None
        for message in early:
            _deliver(self._listener, message)

    async def wait_disconnected(self):
        """Block until the websocket permanently closes (or disconnect())."""
        if self._disconnected is None:
            self._disconnected = asyncio.Event()
        await self._disconnected.wait()

    async def disconnect(self):
        self._connected = False
        if self._disconnected is not None:
            self._disconnected.set()
        await self._close_client()
        if self._listener.on_disconnect:
            self._listener.on_disconnect()

    async def send_message(self, message: str):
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
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._disconnected: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._fatal_reason: str | None = None
        self._answered = False
        self._broadcast_over = False
        self._poll_failures = 0
        self._seen_message_ids: dict[str, None] = {}

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def fatal_disconnect_reason(self) -> str | None:
        """Non-None once the chat is dead for good (stream over / bad ID)."""
        return self._fatal_reason

    async def connect(self, channel: str, video_id: str | None = None):
        """Start polling the live chat of ``video_id`` (or ``channel`` URL)."""
        import pytchat

        from lindoma.chat.youtube_channel import install_channel_lookup

        try:
            target = youtube_video_id(video_id or channel)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from None
        if self._chat is not None:
            await self._terminate_chat()
        if self._thread is not None and self._thread.is_alive():
            raise ConnectionError(
                tr(
                    "Предыдущий опрос YouTube ещё завершается",
                    "The previous YouTube connection is still closing",
                )
            )
        if target != self._channel:
            self._answered = False
            self._poll_failures = 0
            self._seen_message_ids.clear()
        self._channel = target
        self._fatal_reason = None
        self._broadcast_over = False
        self._disconnected = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        self._stop.clear()
        install_channel_lookup()
        # pytchat's default installs a SIGINT handler, which raises outside the main thread.
        create = cast("Callable[..., PytchatCore]", pytchat.create)
        self._chat = create(
            target,
            interruptable=False,
            hold_exception=False,
            processor=YouTubeTextProcessor(),
        )
        self._connected = True
        self._thread = threading.Thread(target=self._pump, name="lindoma-youtube-chat", daemon=True)
        self._thread.start()
        if self._listener.on_connect:
            self._listener.on_connect()

    def _pump(self) -> None:
        """Poll ``pytchat`` for new messages until stopped or the chat dies."""
        import httpx
        from pytchat.exceptions import (
            ChatDataFinished,
            FailedExtractContinuation,
            NoContents,
            RetryExceedMaxCount,
        )

        while not self._stop.is_set():
            chat = self._chat
            if chat is None:
                break
            try:
                chatdata = chat.get()
                # Some pytchat processors hold a transport error and return an empty result.
                if not chat.is_alive():
                    chat.raise_for_status()
                    self._note_end()
                    break
                items = getattr(chatdata, "items", chatdata) or []
                for item in items:
                    if self._stop.is_set():
                        break
                    self._dispatch(item)
                self._answered = True
                self._poll_failures = 0
            except Exception as exc:
                if self._stop.is_set():
                    break
                if isinstance(exc, (NoContents, ChatDataFinished)) and not isinstance(
                    exc, FailedExtractContinuation
                ):
                    self._note_end()
                    break
                self._poll_failures += 1
                status = (
                    exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                )
                transient = isinstance(
                    exc, (OSError, httpx.TransportError, RetryExceedMaxCount)
                ) or (status is not None and (status == 429 or status >= 500))
                if not transient or self._poll_failures >= 3:
                    self._fatal_reason = tr(
                        f"YouTube-чат: ошибка опроса: {type(exc).__name__}",
                        f"YouTube chat: read error: {type(exc).__name__}",
                    )
                break
            interval = getattr(chatdata, "interval", None)
            if not isinstance(interval, (float, int)) or not math.isfinite(interval):
                interval = 0.5
            self._stop.wait(min(threading.TIMEOUT_MAX, max(0.5, interval)))
        self._connected = False
        self._set_disconnected()

    def _note_end(self) -> None:
        """Tell the end of a chat that was read from a chat that never answered."""
        if self._answered:
            self._broadcast_over = True
        elif not self._stop.is_set():
            self._fatal_reason = tr(
                "YouTube-чат недоступен: стрим завершён или ID битый",
                "The YouTube chat is unavailable: the stream is over or the ID is wrong",
            )

    def _dispatch(self, item) -> None:
        text = (getattr(item, "message", "") or "").strip()
        if not text:
            return
        message_id = getattr(item, "id", None)
        if isinstance(message_id, str) and message_id:
            if message_id in self._seen_message_ids:
                return
            self._seen_message_ids[message_id] = None
            if len(self._seen_message_ids) > 512:
                del self._seen_message_ids[next(iter(self._seen_message_ids))]
        author = getattr(item, "author", None)
        user = (getattr(author, "name", "") or "").strip() or "?"
        msg = ChatMessage(
            user=user,
            message=text,
            timestamp=datetime.now(UTC),
            platform="youtube",
            channel=self._channel,
        )
        _deliver(self._listener, msg)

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

    async def wait_disconnected(self) -> bool:
        """Block until the chat poll ends; True when the broadcast is over."""
        if self._disconnected is None:
            self._disconnected = asyncio.Event()
        await self._disconnected.wait()
        return self._broadcast_over

    async def _terminate_chat(self):
        self._stop.set()
        self._connected = False
        chat, self._chat = self._chat, None
        if chat is not None:
            try:
                await asyncio.to_thread(chat.terminate)
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            await asyncio.to_thread(thread.join, 3.0)
        if thread is None or not thread.is_alive():
            self._thread = None

    async def disconnect(self):
        await self._terminate_chat()
        self._set_disconnected()
        if self._listener.on_disconnect:
            self._listener.on_disconnect()

    async def send_message(self, message: str):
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
        import json

        import websockets

        self._channel = channel
        self._ws = await websockets.connect("wss://ws.kick.com")

        await self._ws.send(
            json.dumps(
                {
                    "type": "subscribe",
                    "identifier": f"RoomChannel,{self._channel}",
                    "params": {"room_id": self._room_id(channel)},
                }
            )
        )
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
        # Placeholder, not the Kick chatroom id.
        return hash(channel) % 100000

    async def disconnect(self):
        if self._ws:
            await self._ws.close()
        self._connected = False

    async def send_message(self, message: str):
        pass

    def set_event_listener(self, listener: ChatEventListener):
        self._listener = listener
