"""Chat listener base + Twitch implementation."""

from __future__ import annotations

import asyncio
import math
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Optional, Callable, Protocol, cast
from datetime import datetime, timezone

from lindoma.core.text_limits import DEFAULT_TEXT_LIMIT
from lindoma.core.logger import get_logger
from lindoma.chat.twitch_session import TwitchChannelError as TwitchChannelError, TwitchSessionError, normalize_twitch_channel

if TYPE_CHECKING:
    from twitchio import Client
    from twitchio.authentication.payloads import ValidateTokenPayload
    from twitchio.eventsub.websockets import WebsocketClosed
    from twitchio.models.eventsub_ import ChatMessage as TwitchChatMessage, ChatMessageBadge, SubscriptionRevoked
    from websockets.asyncio.client import ClientConnection
    from lindoma.chat.youtube_text import YouTubeBatch, YouTubeItem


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
    mention_spans: tuple[tuple[int, int], ...] = ()


def clamp_text(text: str, limit: int = DEFAULT_TEXT_LIMIT) -> str:
    """Normalize chat text: collapse whitespace, truncate to ``limit`` chars."""
    text = " ".join(text.split())
    return text[:limit]


@dataclass
class ChatEventListener:
    """Callback container for chat events."""
    on_message: Optional[Callable[[ChatMessage], None]] = None
    on_disconnect: Optional[Callable[[], None]] = None
    on_connect: Optional[Callable[[], None]] = None


def _deliver(callback: Optional[Callable[[ChatMessage], None]], message: ChatMessage) -> None:
    if callback is None:
        return
    try:
        callback(message)
    except Exception:
        # A bad item must not terminate a whole YouTube batch or bubble into
        # TwitchIO's generic callback error reporting (which may include text).
        get_logger("chat").log("chat_capture_gap", level="warning",
                               platform=message.platform, reason="handler_error", count=1)


class BaseChatListener(ABC):
    """Abstract base for chat platform listeners."""

    @abstractmethod
    async def connect(self, channel: str) -> None:
        """Connect to a channel's chat."""
        ...

    @abstractmethod
    async def disconnect(self) -> None:
        """Disconnect from chat."""
        ...

    @abstractmethod
    async def send_message(self, message: str) -> None:
        """Send a message back to chat (if supported)."""
        ...

    @abstractmethod
    def set_event_listener(self, listener: ChatEventListener) -> None:
        """Set callbacks for chat events."""
        ...


class _TwitchConnectionConfigError(RuntimeError):
    """Locally produced connection error whose message is safe to show."""


def _twitch_http_status(exc: BaseException) -> int | None:
    status = getattr(exc, "status", None)
    if type(status) is int:
        return status
    # In TwitchIO 3.3.3 the managed HTTP client's DCF recovery assumes an entry
    # in its token database. Our application owns rotation and does not populate
    # that database. Retain the real 401 rather than retrying IndexError forever.
    if isinstance(exc, IndexError):
        context = exc.__context__
        if context is not None and type(getattr(context, "status", None)) is int and getattr(context, "status", None) == 401:
            from twitchio.exceptions import HTTPException
            if isinstance(context, HTTPException):
                return 401
    return None

def _twitch_connect_error(exc: BaseException) -> RuntimeError | None:
    """G5: classify a Twitch connect error into fatal vs. transient.

    Returns a ``RuntimeError`` (fatal - the supervisor must NOT reconnect) for
    auth/permission/config failures, or ``None`` for transient errors (network
    timeout/DNS/refused, HTTP 5xx) that the supervisor should retry with
    backoff. twitchio raises ``HTTPException`` (carrying ``.status``) for any
    HTTP >= 400 and ``InvalidTokenException`` (a subclass) for bad tokens;
    network failures carry no ``.status``.
    """
    status = _twitch_http_status(exc)
    if isinstance(exc, (_TwitchConnectionConfigError, TwitchSessionError)):
        return exc
    if not isinstance(status, int):
        status = None
    log = get_logger("chat")
    if status == 401:
        log.log(
            "connect_failed",
            level="error",
            platform="twitch",
            error_type="auth",
            fatal=True,
        )
        return TwitchSessionError("auth",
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
        return TwitchSessionError("forbidden",
            "Twitch отказал в доступе (403) — проверь права и scopes токена канала"
        )
    if status is not None and (status == 429 or status >= 500):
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
        return TwitchSessionError("conflict" if status==409 else "api", f"Twitch API error {status}")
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

    Credentials are read from explicit environment or platform-specific
    profile storage (see README):
    ``LINDOMA_TWITCH_CLIENT_ID`` and ``LINDOMA_TWITCH_TOKEN`` (user
    access token with the ``user:read:chat`` scope). Anonymous chat
    reading is not possible with twitchio 3.x: EventSub subscriptions
    over websocket require a user access token.
    """

    _EARLY_LIMIT = 1024  # only during the REST/WebSocket subscription race
    VALIDATE_INTERVAL = 55 * 60  # leave headroom below Twitch's hourly limit

    def __init__(self, client_id: str | None = None, token: str | None = None) -> None:
        self._client_id = client_id
        self._token = token
        self._client: Client | None = None
        self._validation_task: asyncio.Task[None] | None = None
        self._channel = ""
        self._session_stage = "channel_input"
        self._listener = ChatEventListener()
        self._connected = False
        self._disconnected: asyncio.Event | None = None
        self._fatal_disconnect_reason: str | None = None  # G5: mid-stream fatal cause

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
                raise TwitchSessionError("auth","Токен Twitch недействителен — обнови его: setup_twitch(.bat)")
            return ((self._client_id or "").strip(),
                    (self._token or "").strip().removeprefix("oauth:").strip())
        from lindoma.core.twitch_auth import get_valid_token

        auth = get_valid_token(rejected_token=rejected_token)
        if not auth.ok:
            if auth.status == "temporary":
                raise ConnectionError(auth.error or "Авторизация Twitch временно недоступна")
            if auth.status == "config_error":
                raise TwitchSessionError("not_configured",auth.error or "Ошибка настроек Twitch")
            if auth.status == "reauth_required":
                raise TwitchSessionError("auth","Требуется повторная авторизация Twitch: обнови токен через setup_twitch(.bat)")
            raise TwitchSessionError("not_configured",
                "Twitch credentials missing: set LINDOMA_TWITCH_CLIENT_ID and "
                "LINDOMA_TWITCH_TOKEN (user access token, scope user:read:chat) "
                "in the environment or configure the active profile — see README."
            )
        return auth.client_id or "", (auth.token or "").removeprefix("oauth:").strip()

    def _record_stage(self, outcome: str, error_code: str | None = None) -> None:
        fields = {"platform": "twitch", "stage": self._session_stage, "outcome": outcome}
        if error_code is not None:
            fields["error_code"] = error_code
        get_logger("chat").log("twitch_session_stage", **fields)

    def _failure_code(self, exc: BaseException) -> str:
        if isinstance(exc, TwitchSessionError):
            return exc.code
        status = _twitch_http_status(exc)
        if status == 401:
            return "auth"
        if status == 403:
            return "forbidden"
        if status == 409:
            return "conflict"
        if (isinstance(status, int) and (status >= 500 or status == 429)) or isinstance(exc, (ConnectionError, OSError, TimeoutError)):
            return "network"
        if isinstance(status, int):
            return "api"
        if isinstance(exc, _TwitchConnectionConfigError):
            if self._session_stage == "channel_lookup":
                return "channel_not_found"
            if self._session_stage == "token_validate":
                return "auth"
            if self._session_stage == "eventsub_subscribe":
                return "conflict"
        if self._session_stage == "credentials" and isinstance(exc, RuntimeError):
            return "not_configured" if str(exc).startswith("Twitch credentials missing") else "auth"
        return "unexpected"

    async def connect(self, channel: str) -> None:
        """Subscribe to a channel's chat via EventSub websocket (non-blocking).

        Messages arrive through ``self._listener.on_message`` as normalized
        ``ChatMessage`` objects. twitchio reconnects transient websocket
        drops on its own; a permanent close fires ``event_websocket_closed``
        -> ``on_disconnect`` callback and sets ``wait_disconnected()``.
        """
        from lindoma.core.privacy import require_network
        require_network()
        self._session_stage = "channel_input"
        try:
            channel = normalize_twitch_channel(channel)
            self._session_stage = "credentials"
            client_id, access_token = await asyncio.to_thread(self._resolve_credentials)
        except Exception as exc:
            self._record_stage("error", self._failure_code(exc))
            raise
        for attempt in range(2):
            try:
                await self._connect_once(channel, client_id, access_token)
                self._record_stage("ok")
                return
            except asyncio.CancelledError:
                await self._close_client()
                raise
            except Exception as exc:
                # The websocket may revoke our subscription before the REST
                # confirmation arrives (or while the HTTP call is failing).
                # Preserve the terminal revocation instead of retrying it as
                # an ordinary handshake transport error.
                if cast(str, self._session_stage) == "eventsub_subscribe" and self._fatal_disconnect_reason:
                    exc = TwitchSessionError("revoked", self._fatal_disconnect_reason)
                self._record_stage("error", self._failure_code(exc))
                await self._close_client()
                if _twitch_http_status(exc) == 401 and attempt == 0:
                    self._session_stage = "credentials"
                    try:
                        client_id, access_token = await asyncio.to_thread(
                            self._resolve_credentials, access_token
                        )
                    except Exception as refresh_error:
                        self._record_stage("error", self._failure_code(refresh_error))
                        raise
                    continue
                fatal = _twitch_connect_error(exc)
                if fatal is not None:
                    raise fatal from None
                raise ConnectionError("Соединение с Twitch временно недоступно.") from None

    async def _close_client(self) -> None:
        # Detach first so late callbacks from an old websocket cannot change a
        # new session, including callbacks caused by close() itself.
        self._connected = False
        client, self._client = self._client, None
        task, self._validation_task = self._validation_task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if client is not None:
            try:
                await client.close()
            except Exception:
                # Best-effort cleanup cannot hide the original connection error.
                pass

    @staticmethod
    async def _validate_access(client_id: str, access_token: str) -> ValidateTokenPayload:
        # The managed HTTP client may intercept a 401 for a DCF token and
        # try its own refresh. Lindoma is the sole owner of refresh rotation.
        from twitchio.authentication.oauth import OAuth
        oauth = OAuth(client_id=client_id)
        try:
            result = await asyncio.wait_for(oauth.validate_token(access_token), timeout=15)
        finally:
            await oauth.close()
        if not result.user_id:
            raise TwitchSessionError("auth","LINDOMA_TWITCH_TOKEN is not a user access token.")
        if result.client_id != client_id or "user:read:chat" not in {str(x) for x in result.scopes}:
            raise TwitchSessionError("auth","Токен Twitch не соответствует приложению или правам чата.")
        return result

    def _validation_delay(self, validated: ValidateTokenPayload) -> float:
        ttl = getattr(validated, "expires_in", None)
        if isinstance(ttl, int) and not isinstance(ttl, bool) and ttl > 0:
            return min(self.VALIDATE_INTERVAL, ttl + 1)
        return self.VALIDATE_INTERVAL

    async def _validate_session(self, client: Client, client_id: str, access_token: str, validated: ValidateTokenPayload) -> None:
        """Validate this exact session hourly; the supervisor owns reconnection."""
        disconnected = self._disconnected
        assert disconnected is not None  # The confirmed subscription initialized it.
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
                    reason = "Учётная запись Twitch изменилась: подключись заново."
                else:
                    continue
            except Exception as exc:
                if getattr(exc, "status", None) == 401:
                    # Do not keep delivering messages on a rejected token. A
                    # rotated stored pair will be read by the next connect().
                    self._connected = False
                    try:
                        await asyncio.to_thread(self._resolve_credentials, access_token)
                    except ConnectionError:
                        pass  # temporary: let the supervisor retry
                    except RuntimeError as err:
                        reason = str(err)  # sanitized by _resolve_credentials
                else:
                    fatal = _twitch_connect_error(exc)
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

    async def _connect_once(self, channel: str, client_id: str, access_token: str) -> None:
        import twitchio
        from twitchio.eventsub import ChatMessageSubscription

        await self._close_client()
        self._channel = normalize_twitch_channel(channel)
        self._session_stage = "client_login"
        self._fatal_disconnect_reason = None  # G5: fresh connect, no stale fatal reason
        self._disconnected = asyncio.Event()
        self._client = client = twitchio.Client(client_id=client_id)
        # User access token is installed as the client's app token; login()
        # validates nothing itself when a token is passed, so do it here.
        await self._client.login(token=access_token, load_tokens=False, save_tokens=False)

        self._session_stage = "token_validate"
        validated = await self._validate_access(client_id, access_token)
        reader_id = validated.user_id
        assert reader_id is not None  # _validate_access verified a user token.

        self._session_stage = "channel_lookup"
        users = await self._client.fetch_users(logins=[self._channel])
        if not users:
            raise TwitchSessionError("channel_not_found","Twitch channel not found.")
        broadcaster_id = users[0].id
        self._session_stage = "eventsub_subscribe"

        # EventSub notifications and the HTTP subscription confirmation travel
        # independently. Keep a bounded, per-attempt FIFO: never deliver an
        # unconfirmed/revoked subscription's early messages to the runtime.
        early: list[ChatMessage] = []
        early_dropped = 0
        confirming = True
        disconnected = self._disconnected
        assert disconnected is not None  # This subscription owns the event above.

        # twitchio maps subscription_type "channel.chat.message" to event
        # name "message" (Websocket._process_notification + _SUB_MAPPING),
        # so the listener function MUST be named event_message.
        @self._client.listen()
        async def event_message(event: TwitchChatMessage) -> None:
            nonlocal early_dropped
            if (self._client is not client or disconnected.is_set()
                    or (not self._connected and not confirming)):
                return
            raw_text = getattr(event, "text", "") or ""
            text = raw_text.strip()
            if not text:
                return
            badges: Sequence[ChatMessageBadge] = getattr(event, "badges", None) or []
            chatter = getattr(event, "chatter", None)
            user = (
                getattr(chatter, "display_name", None)
                or getattr(chatter, "name", None)
                or "?"
            )
            colour = getattr(event, "colour", None)
            from lindoma.core.mention_speech import trusted_twitch_spans
            trusted = trusted_twitch_spans(text, getattr(event, "fragments", ()) or ()) if text == raw_text else ()
            msg = ChatMessage(
                user=user,
                message=text,
                timestamp=datetime.now(timezone.utc),
                platform="twitch",
                user_color=str(colour) if colour else None,
                is_mod=any(getattr(b, "set_id", "") == "moderator" for b in badges),
                badges=[b.set_id for b in badges if getattr(b, "set_id", "")],
                channel=self._channel,
                mention_spans=trusted,
            )
            if confirming:
                if len(early) < self._EARLY_LIMIT:
                    early.append(msg)
                else:
                    early_dropped += 1
            else:
                _deliver(self._listener.on_message, msg)

        @self._client.listen()
        async def event_websocket_closed(_event: WebsocketClosed) -> None:
            if self._client is not client:
                return
            self._connected = False
            if self._disconnected is not None:
                self._disconnected.set()
            if self._listener is not None and self._listener.on_disconnect:
                self._listener.on_disconnect()

        @self._client.listen()
        async def event_subscription_revoked(_event: SubscriptionRevoked) -> None:
            if self._client is not client:
                return
            # EventSub has no documented "expired token" revocation reason.
            # Do not silently retry a subscription whose grant was revoked.
            self._connected = False
            reason = getattr(getattr(_event, "status", None), "value", None)
            explanations = {
                "authorization_revoked": "доступ Twitch отозван, нужна повторная авторизация",
                "user_removed": "учётная запись Twitch больше недоступна",
                "version_removed": "версия подписки больше не поддерживается",
            }
            detail = explanations.get(reason if isinstance(reason, str) else "", "проверь настройки Twitch")
            self._fatal_disconnect_reason = f"Подписка на чат отозвана — {detail}."
            if self._disconnected is not None:
                self._disconnected.set()
            if self._listener is not None and self._listener.on_disconnect:
                self._listener.on_disconnect()

        subscription = await self._client.subscribe_websocket(
            ChatMessageSubscription(
                broadcaster_user_id=broadcaster_id,
                user_id=reader_id,
            ),
            token_for=reader_id,
        )
        if subscription is None:
            # TwitchIO returns None on a 409 and does not register a
            # subscription on this websocket. Do not claim to be receiving chat.
            raise TwitchSessionError("conflict",
                "Подписка на чат Twitch уже занята. Закрой другое подключение и повтори."
            )
        if self._client is not client or disconnected.is_set():
            raise ConnectionError("Twitch отключился во время подписки.")
        confirming = False
        self._connected = True
        self._validation_task = asyncio.create_task(
            self._validate_session(client, client_id, access_token, validated),
            name="lindoma-twitch-validate",
        )
        if self._listener.on_connect:
            self._listener.on_connect()
        # No await between flipping confirming and draining; later events
        # cannot overtake the buffered, now-confirmed messages on this loop.
        for msg in early:
            _deliver(self._listener.on_message, msg)
        early.clear()
        if early_dropped:
            get_logger("chat").log("chat_capture_gap", level="warning", platform="twitch",
                                   reason="handshake_overflow", count=early_dropped)

    async def wait_disconnected(self) -> None:
        """Block until the websocket permanently closes (or disconnect())."""
        if self._disconnected is None:
            self._disconnected = asyncio.Event()
        await self._disconnected.wait()

    async def disconnect(self) -> None:
        self._connected = False
        if self._disconnected is not None:
            self._disconnected.set()
        await self._close_client()
        if self._listener.on_disconnect:
            self._listener.on_disconnect()

    async def send_message(self, message: str) -> None:
        # twitchio v3 sends via the message context (ctx.send), not the
        # client — real send support lands with the message-pump step.
        pass

    def set_event_listener(self, listener: ChatEventListener) -> None:
        self._listener = listener


class _PollingChat(Protocol):
    """pytchat is untyped; custom processor returns a text-only batch."""

    def get(self) -> YouTubeBatch | Iterable[YouTubeItem]: ...

    def is_alive(self) -> bool: ...

    def raise_for_status(self) -> None: ...

    def terminate(self) -> None: ...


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

    def __init__(self) -> None:
        self._channel = ""
        self._listener = ChatEventListener()
        self._connected = False
        self._chat: _PollingChat | None = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._disconnected: Optional[asyncio.Event] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        # M2: why the chat died, surfaced as a clear status instead of an
        # endless reconnect loop into a finished stream / broken ID.
        self._fatal_reason: Optional[str] = None
        self._normal_end = False
        self._had_poll = False
        self._poll_failures = 0
        self._seen_message_ids: dict[str, None] = {}

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def fatal_disconnect_reason(self) -> Optional[str]:
        """M2: non-None once the chat is dead for good (stream over / bad ID)."""
        return self._fatal_reason

    @property
    def normal_end(self) -> bool:
        """A confirmed terminal end, distinct from an error or cancellation."""
        return self._normal_end

    async def connect(self, channel: str, video_id: Optional[str] = None) -> None:
        """Start polling the live chat of ``video_id`` (or ``channel`` URL)."""
        from lindoma.core.privacy import require_network
        require_network()
        import pytchat

        from lindoma.chat.youtube_target import youtube_video_id
        try:
            target = youtube_video_id(video_id or channel or "")
        except ValueError as exc:
            raise RuntimeError(str(exc)) from None
        if self._chat is not None:
            await self._terminate_chat()
        if self._thread is not None and self._thread.is_alive():
            raise ConnectionError("Предыдущий опрос YouTube ещё завершается")
        if target != self._channel:
            self._poll_failures = 0
            self._had_poll = False
            self._seen_message_ids.clear()
        self._channel = target
        self._fatal_reason = None
        self._normal_end = False
        self._disconnected = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        self._stop.clear()
        # interruptable=False: pytchat's default installs a SIGINT handler,
        # which raises outside the main thread — and the controller connects
        # from its worker thread.
        from lindoma.chat.youtube_text import YouTubeTextProcessor
        self._chat = cast(_PollingChat, pytchat.create(
            target, interruptable=False, hold_exception=False, processor=YouTubeTextProcessor()))
        self._connected = True
        self._thread = threading.Thread(
            target=self._pump, name="lindoma-youtube-chat", daemon=True
        )
        self._thread.start()
        if self._listener.on_connect:
            self._listener.on_connect()

    def _pump(self) -> None:
        """Poll ``pytchat`` for new messages until stopped or the chat dies."""
        import httpx

        from pytchat.exceptions import ChatDataFinished, RetryExceedMaxCount

        while not self._stop.is_set():
            chat = self._chat
            if chat is None:
                break
            try:
                if not chat.is_alive():
                    chat.raise_for_status()
                    if not self._stop.is_set():
                        self._normal_end = self._had_poll
                        if not self._normal_end:
                            self._fatal_reason = "YouTube-чат недоступен: стрим завершён или ID битый"
                    break
                chatdata = chat.get()
                items = cast("Iterable[YouTubeItem]", getattr(chatdata, "items", chatdata) or [])
                for item in items:
                    if self._stop.is_set():
                        break
                    self._dispatch(item)
                    self._had_poll = True
                # Some pytchat processors hold a transport exception and return
                # an empty result. Check before resetting the retry budget.
                if not chat.is_alive():
                    chat.raise_for_status()
                    if not self._stop.is_set():
                        self._normal_end = self._had_poll
                        if not self._normal_end:
                            self._fatal_reason = "YouTube-чат недоступен: стрим завершён или ID битый"
                    break
                self._had_poll = True
                self._poll_failures = 0
            except Exception as exc:
                if self._stop.is_set():
                    break
                # Pytchat 0.5.5 explicitly distinguishes archive EOF from
                # FailedExtractContinuation (a subclass). Ambiguous absence of
                # contents or an invalid ID remains an error.
                if type(exc) is ChatDataFinished and self._had_poll:
                    self._normal_end = True
                    break
                self._poll_failures += 1
                status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                transient = isinstance(exc, (OSError, httpx.TransportError, RetryExceedMaxCount)) or (
                    status is not None and (status == 429 or status >= 500)
                )
                if not transient or self._poll_failures >= 3:
                    self._fatal_reason = f"YouTube-чат: ошибка опроса: {type(exc).__name__}"
                break
            interval = getattr(chatdata, "interval", None)
            if not isinstance(interval, (float, int)) or not math.isfinite(interval):
                interval = 0.5
            self._stop.wait(min(threading.TIMEOUT_MAX, max(0.5, interval)))
        self._connected = False
        self._set_disconnected()

    def _dispatch(self, item: YouTubeItem) -> None:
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
            timestamp=datetime.now(timezone.utc),
            platform="youtube",
            channel=self._channel,
        )
        _deliver(self._listener.on_message, msg)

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

    async def wait_disconnected(self) -> None:
        """Block until the chat poll ends (stream over or disconnect())."""
        if self._disconnected is None:
            self._disconnected = asyncio.Event()
        await self._disconnected.wait()

    async def _terminate_chat(self) -> None:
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

    async def disconnect(self) -> None:
        await self._terminate_chat()
        self._set_disconnected()
        if self._listener.on_disconnect:
            self._listener.on_disconnect()

    async def send_message(self, message: str) -> None:
        # YouTube live-chat writing needs an OAuth-scoped API client; reading
        # is the only direction this step implements.
        pass

    def set_event_listener(self, listener: ChatEventListener) -> None:
        self._listener = listener


class KickListener(BaseChatListener):
    """Kick.chat WebSocket listener."""

    def __init__(self) -> None:
        self._channel = ""
        self._listener = ChatEventListener()
        self._connected = False
        self._ws: ClientConnection | None = None

    async def connect(self, channel: str) -> None:
        """Connect to Kick chat via WebSocket."""
        from lindoma.core.privacy import require_network
        require_network()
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

    async def disconnect(self) -> None:
        if self._ws:
            await self._ws.close()
        self._connected = False

    async def send_message(self, message: str) -> None:
        pass

    def set_event_listener(self, listener: ChatEventListener) -> None:
        self._listener = listener
