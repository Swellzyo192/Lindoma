"""HTTP API server for OBS/Stream Deck integration.

Status: the core /api/* endpoints (voices, speak, queue, settings, stats) are
real and covered by tests. The /obs/* endpoints and the Stream Deck wiring are
EXPERIMENTAL / not proven — those are exercised in tests only against stubbed
OBS and deck connections, so treat them as work in progress.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
import ipaddress
import re
import time
import uuid
from typing import NoReturn, Optional, TYPE_CHECKING, TypedDict
from urllib.parse import urlparse

import logging
logger = logging.getLogger(__name__)

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from threading import Thread
    from uvicorn import Config
    from lindoma.voices.registry import VoiceRegistry

from lindoma import __version__
from lindoma.hardware.performance import PerformanceUnavailable
from lindoma.obs import (
    OBSConnection, OBSEvent, OBSTriggerEngine,
    OBSTrigger, OBSAction, TriggerAction, create_default_triggers,
    BROWSER_SOURCE_HTML,
)
from lindoma.streamdeck import (
    StreamDeckManager,
    DeckLayout,
    StreamDeckActionHandler,
)
from lindoma.tts.piper_engine import PiperModelNotReady
from lindoma.tts.kokoro_engine import KokoroModelNotReady
from lindoma.tts.silero_engine import SILERO_VOICE_IDS, CIS_VOICE_IDS, SileroNotReadyError
from lindoma.tts.silero_worker import MAX_TEXT as SILERO_MAX_TEXT
from lindoma.tts import (
    InstanceManager,
    InstanceConfig,
    InstanceState,
    InstancePriority,
    VoiceSource,
)


# ============================================
# Origin / Host guard (G6 / M1)
# ============================================

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_DEFAULT_ALLOWED_HOSTS = frozenset({"localhost"})
_MAX_BODY = 24 * 1024
_BODY_SECONDS = 5
_ROUTE_SECONDS = 20
_MAX_REQUESTS = 16
_SYNTH_SECONDS = 15
_MAX_SYNTH = 2
_MAX_AUDIO_BYTES = 16 * 1024 * 1024
_QUEUE_SECONDS = 300
_MAX_TRIGGERS = 32
# Restricted strings are used as model identifiers or labels, not paths.
_VOICE_ID = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$"


def _loopback_ip(value: str) -> bool:
    try:
        # Only numeric IP addresses. Never resolve hostnames or trust their DNS.
        return "%" not in value and ipaddress.ip_address(value).is_loopback
    except (ValueError, TypeError):
        return False


def require_loopback_bind(host: str) -> None:
    if host not in ("127.0.0.1", "::1"):
        raise ValueError("The experimental API binds only to 127.0.0.1 or ::1")


def _split_host_port(host_header: str) -> tuple[str, int | None]:
    match = re.fullmatch(r"(\[[0-9a-fA-F:]+\]|[a-zA-Z0-9.]+)(?::([0-9]{1,5}))?", host_header)
    if not match:
        return "", None
    hostname = match[1].strip("[]").lower()
    port = int(match[2]) if match[2] is not None else None
    if port is not None and not 1 <= port <= 65535:
        return "", None
    return hostname, port


def _host_allowed(host_header: str) -> bool:
    host, _ = _split_host_port(host_header)
    return host in _DEFAULT_ALLOWED_HOSTS or _loopback_ip(host)


def _origin_trusted(origin: str, host_header: str) -> bool:
    try:
        parsed = urlparse(origin)
        if (parsed.scheme != "http" or parsed.path or parsed.params or parsed.query
                or parsed.fragment or parsed.username is not None or not parsed.hostname):
            return False
        host, port = _split_host_port(host_header)
        return parsed.hostname.lower() == host and (parsed.port or 80) == (port or 80)
    except ValueError:
        return False


class _LocalAPI:
    """Defense in depth for the unauthenticated, direct-loopback-only API."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._active = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_private(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                fields = [(k, v) for k, v in message.get("headers", [])
                          if k.lower() not in (b"cache-control", b"x-content-type-options")]
                fields.extend([(b"cache-control", b"no-store"),
                               (b"x-content-type-options", b"nosniff")])
                message = {**message, "headers": fields}
            await send(message)

        async def reject(status: int, detail: str) -> None:
            await JSONResponse({"detail": detail}, status_code=status)(scope, receive, send_private)

        peer = scope.get("client")
        headers = Headers(scope=scope)
        hosts = headers.getlist("host")
        if (not peer or not _loopback_ip(peer[0]) or len(hosts) != 1
                or not _host_allowed(hosts[0])):
            await reject(403, "Direct local connections only")
            return
        if any(name in {"forwarded", "via"} or name.startswith("x-forwarded-")
               for name in headers.keys()):
            await reject(403, "Forwarded connections are not supported")
            return
        origins = headers.getlist("origin")
        if (len(origins) > 1 or (origins and not _origin_trusted(origins[0], hosts[0]))
                or headers.get("sec-fetch-site") not in (None, "same-origin", "none")):
            await reject(403, "Same-origin requests only")
            return

        async def dispatch(forward: Receive) -> None:
            try:
                async with asyncio.timeout(_ROUTE_SECONDS):
                    await self.app(scope, forward, send_private)
            except TimeoutError:
                if response_started:
                    raise
                await reject(504, "Local API operation timed out")

        if self._active >= _MAX_REQUESTS:
            await reject(503, "Local API is busy")
            return
        self._active += 1
        try:
            if scope["method"] in _MUTATING_METHODS:
                if headers.get("content-encoding", "identity") != "identity":
                    await reject(415, "Encoded request bodies are not supported")
                    return
                declared = headers.get("content-length")
                if declared is not None:
                    if not re.fullmatch(r"[0-9]{1,10}", declared):
                        await reject(400, "Invalid content length")
                        return
                    if int(declared) > _MAX_BODY:
                        await reject(413, "Request body is too large")
                        return
                body = bytearray()
                over_limit = False
                try:
                    async with asyncio.timeout(_BODY_SECONDS):
                        while True:
                            chunk = await receive()
                            if chunk["type"] == "http.disconnect":
                                return
                            payload = chunk.get("body", b"")
                            if len(body) + len(payload) > _MAX_BODY:
                                over_limit = True
                                break
                            body.extend(payload)
                            if not chunk.get("more_body", False):
                                break
                except TimeoutError:
                    await reject(408, "Request body timed out")
                    return
                if over_limit:
                    await reject(413, "Request body is too large")
                    return
                if body and headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
                    await reject(415, "Expected application/json")
                    return

                sent_body = False

                async def replay() -> Message:
                    nonlocal sent_body
                    if not sent_body:
                        sent_body = True
                        return {"type": "http.request", "body": bytes(body), "more_body": False}
                    return await receive()

                await dispatch(replay)
            else:
                await dispatch(receive)
        finally:
            self._active -= 1


def local_uvicorn_config(app: ASGIApp, host: str, port: int, *, log_level: str = "warning") -> Config:
    require_loopback_bind(host)
    import uvicorn

    return uvicorn.Config(
        app, host=host, port=port, log_level=log_level, proxy_headers=False,
        ws="none", access_log=False, timeout_keep_alive=3, limit_concurrency=24,
    )


# ============================================
# API Models
# ============================================

def _is_imported_voice(voice: str) -> bool:
    # Desktop-only: local user-supplied artifacts may have separate trust terms.
    return voice.casefold().startswith(("userpiper-", "userkokoro-", "silero_custom_", "usersilero-", "custom-"))


def _validate_silero_route(source: str, voice: str, speed: float = 1.0) -> None:
    from lindoma.core.piper_assets import PINNED_VOICES
    from lindoma.voices.kokoro_ru_catalog import RU_NAMES
    if voice.startswith("kokoro_ru_") and (voice not in RU_NAMES or source != VoiceSource.KOKORO):
        raise HTTPException(status_code=422, detail="A managed Kokoro RU voice requires source=kokoro")
    if source == VoiceSource.PIPER and voice not in PINNED_VOICES:
        raise HTTPException(status_code=422, detail="Only managed Piper voices are available via API")
    if _is_imported_voice(voice):
        raise HTTPException(status_code=422, detail="Imported voices are desktop-only")
    if source == VoiceSource.SILERO:
        if voice not in SILERO_VOICE_IDS + CIS_VOICE_IDS or not 0.5 <= speed <= 2.0:
            raise HTTPException(status_code=422, detail="Invalid Silero speaker or speed")
    elif voice.startswith(("silero_ru_", "silero_cis_ru_")):
        raise HTTPException(status_code=422, detail="Silero voices require source=silero")


class SpeakRequest(BaseModel):
    """Request to speak a text."""
    text: str = Field(..., min_length=1, max_length=5000)
    voice: str = Field(..., pattern=_VOICE_ID)
    volume: float = Field(default=1.0, ge=0.0, le=1.0)
    priority: str = Field(default="normal", pattern="^(low|normal|high)$")
    instance_id: Optional[str] = Field(default=None, max_length=64)
    source: Optional[str] = Field(default=None, max_length=16)


class SpeakResponse(BaseModel):
    request_id: str
    status: str
    message: str


class QueueItem(BaseModel):
    request_id: str
    voice: str
    text_length: int
    volume: float
    status: str
    priority: str


class VoiceResponse(BaseModel):
    id: str
    name: str
    language: str
    source: str
    quality: str
    is_favorite: bool


class SettingsRequest(BaseModel):
    default_volume: float = Field(default=1.0, ge=0.0, le=1.0)
    language: Optional[str] = Field(default=None, max_length=64)
    source: Optional[str] = Field(default=None, max_length=16)


class InstanceCreateRequest(BaseModel):
    """Request to create a new TTS instance."""
    name: str = Field(..., min_length=1, max_length=64)
    voice_id: str = Field(..., pattern=_VOICE_ID)
    source: str = Field(default="edge", pattern="^(edge|piper|kokoro|silero)$")
    volume: float = Field(default=1.0, ge=0.0, le=1.0)
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    priority: str = Field(default="normal", pattern="^(low|normal|high)$")
    language: Optional[str] = Field(default=None, max_length=64)


class InstanceUpdateRequest(BaseModel):
    """Request to update an existing TTS instance."""
    voice_id: Optional[str] = Field(default=None, pattern=_VOICE_ID)
    volume: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    speed: Optional[float] = Field(default=None, ge=0.25, le=4.0)
    enabled: Optional[bool] = None


class DeckFlashRequest(BaseModel):
    key: int = Field(default=0, ge=0, le=31)
    times: int = Field(default=2, ge=1, le=3)


class DeckLabelRequest(BaseModel):
    key: int = Field(default=0, ge=0, le=31)
    label: str = Field(default="", max_length=64)


class TriggerActionRequest(BaseModel):
    action: TriggerAction
    params: dict = Field(default_factory=dict, max_length=12)


class TriggerRequest(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=96)
    event: OBSEvent
    actions: list[TriggerActionRequest] = Field(min_length=1, max_length=8)
    enabled: bool = True
    cooldown: float = Field(default=0.0, ge=0, le=3600)
    condition: Optional[str] = Field(default=None, max_length=96)


# ============================================
# Server state
# ============================================

class _OBSConfig(TypedDict, total=False):
    host: str
    port: int
    password: str
    auto_triggers: bool
    api_host: str
    api_port: int


class _DeckConfig(TypedDict, total=False):
    host: str
    port: int
    layout: str
    auto_start: bool


class _APISettings(TypedDict):
    default_volume: float
    default_language: str | None
    default_source: str | None


class APIServer:
    """HTTP API server for OBS/Stream Deck."""

    def __init__(self, registry: VoiceRegistry, obs_config: _OBSConfig | None = None,
                 deck_config: _DeckConfig | None = None) -> None:
        self.registry = registry
        self.obs_config: _OBSConfig = obs_config or {}
        self.deck_config: _DeckConfig = deck_config or {}
        self.obs = OBSConnection(
            host=self.obs_config.get("host", "127.0.0.1"),
            port=self.obs_config.get("port", 4455),
            password=self.obs_config.get("password", ""),
        )
        self.trigger_engine = OBSTriggerEngine(self.obs, self.obs_config)
        self._setup_default_triggers()

        # Stream Deck
        self.deck = StreamDeckManager(
            host=self.deck_config.get("host", "127.0.0.1"),
            port=self.deck_config.get("port", 5250),
            layout=DeckLayout(self.deck_config.get("layout", "mixed")),
        )
        self._deck_handler: Optional[StreamDeckActionHandler] = None
        if self.deck_config.get("auto_start"):
            self._setup_streamdeck()

        @asynccontextmanager
        async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
            try:
                yield
            finally:
                # Explicit API instances may keep a warm optional CPU process.
                for instance in list(self.instance_manager.instances.values()):
                    if instance.config.source == VoiceSource.SILERO:
                        self.instance_manager.remove_instance(instance.id)

        self.app = FastAPI(
            lifespan=lifespan,
            title="Lindoma API",
            version=__version__,
            description="Experimental TTS API; the desktop playback queue is not connected.",
            docs_url=None, redoc_url=None, openapi_url=None,
        )
        self.app.add_middleware(_LocalAPI)

        @self.app.exception_handler(RequestValidationError)
        async def invalid_request(_request: Request, _error: RequestValidationError) -> JSONResponse:
            # Pydantic's default errors include input values; never echo text.
            return JSONResponse({"detail": "Invalid request"}, status_code=422)

        self._setup_routes()
        self._queue: list[QueueItem] = []
        self._current: Optional[QueueItem] = None
        self._queue_paused = False
        self._deck_flash_ready = 0.0
        self._api_queue_limit = 50
        self._queue_expiry: dict[str, float] = {}
        self._synthesis: set[asyncio.Task[bytes | None]] = set()
        self._settings: _APISettings = {
            "default_volume": 1.0,
            "default_language": None,
            "default_source": None,
        }
        self._obs_status_cache: dict[str, object] = {"connected": False}

        # ─── TTS Instance Manager ─────────────────────────────────
        self.instance_manager = InstanceManager()

    def _setup_default_triggers(self) -> None:
        """Initialize default triggers if OBS connection is configured."""
        if self.obs_config.get("auto_triggers", True):
            engine = create_default_triggers(self.obs, self.obs_config)
            for t in engine.triggers.values():
                self.trigger_engine.add_trigger(t)

    async def _update_obs_status(self) -> None:
        """Update cached OBS status (non-blocking)."""
        if not self.obs._connected:
            return
        try:
            status = await self.obs.get_status()
            self._obs_status_cache = status
        except Exception:
            pass

    def _setup_streamdeck(self) -> None:
        """Initialize the Stream Deck action handler."""
        if self._deck_handler:
            return
        host = self.obs_config.get("api_host", "127.0.0.1")
        if host == "::1":
            host = "[::1]"
        self._deck_handler = StreamDeckActionHandler(
            deck=self.deck,
            obs_connection=self.obs,
            api_base_url=f"http://{host}:{self.obs_config.get('api_port', 8080)}",
        )
        logger.info("Stream Deck action handler initialized")

    def _prune_queue(self) -> None:
        now = time.monotonic()
        self._queue[:] = [item for item in self._queue if self._queue_expiry[item.request_id] > now]
        self._queue_expiry = {item.request_id: self._queue_expiry[item.request_id] for item in self._queue}

    def _validate_metadata_voice(self, request: SpeakRequest) -> None:
        source = request.source
        if source is None:
            registered = self.registry.get_voice_by_id(request.voice)
            source = registered.source if registered is not None else VoiceSource.PIPER
        if source not in {VoiceSource.PIPER, VoiceSource.KOKORO, VoiceSource.SILERO, VoiceSource.EDGE}:
            raise HTTPException(status_code=422, detail="Unknown TTS engine")
        _validate_silero_route(source, request.voice)

    def _queue_summary(self, request: SpeakRequest) -> QueueItem:
        self._validate_metadata_voice(request)
        self._prune_queue()
        if len(self._queue) >= self._api_queue_limit:
            raise HTTPException(status_code=409, detail="Experimental API queue is full")
        item = QueueItem(
            request_id=str(uuid.uuid4())[:8], voice=request.voice, text_length=len(request.text),
            volume=request.volume, status="queued", priority=request.priority,
        )
        self._queue.append(item)
        self._queue_expiry[item.request_id] = time.monotonic() + _QUEUE_SECONDS
        return item

    @staticmethod
    def _public_instance(status: Mapping[str, object]) -> dict[str, object]:
        return {key: value for key, value in status.items() if key != "current_text"}

    def _finish_synthesis(self, job: asyncio.Task[bytes | None]) -> None:
        self._synthesis.discard(job)
        if not job.cancelled():
            job.exception()  # A timed-out client no longer awaits the exception.

    def _setup_routes(self) -> None:
        # Return annotations are static contracts. Keep formerly unconstrained
        # response models disabled explicitly to preserve the existing HTTP API.
        @self.app.get("/api/health", response_model=None)
        async def health() -> dict[str, str | int]:
            self._prune_queue()
            return {"status": "ok", "version": __version__, "queue_size": len(self._queue)}

        @self.app.get("/api/voices", response_model=list[VoiceResponse])
        async def list_voices() -> list[VoiceResponse]:
            try:
                voices = self.registry.filter_voices(None)
                return [VoiceResponse(
                    id=v.id, name=v.name, language=v.language,
                    source=v.source.value, quality=v.quality.value,
                    is_favorite=self.registry.is_favorite(v.id),
                ) for v in voices if not _is_imported_voice(v.id)]
            except Exception:
                # Only failures reach the log — a successful request says nothing.
                logger.warning("list_voices failed")
                raise HTTPException(status_code=500, detail="Voice catalog unavailable") from None

        @self.app.get("/api/voices/{language}", response_model=list[VoiceResponse])
        async def list_voices_by_language(language: str) -> list[VoiceResponse]:
            try:
                voices = self.registry.get_voices_by_language(language)
                return [VoiceResponse(
                    id=v.id, name=v.name, language=v.language,
                    source=v.source.value, quality=v.quality.value,
                    is_favorite=self.registry.is_favorite(v.id),
                ) for v in voices if not _is_imported_voice(v.id)]
            except Exception:
                logger.warning("list_voices_by_language failed")
                raise HTTPException(status_code=500, detail="Voice catalog unavailable") from None

        @self.app.post("/api/speak", response_model=SpeakResponse)
        async def speak(req: SpeakRequest) -> SpeakResponse:
            item = self._queue_summary(req)
            request_id = item.request_id
            return SpeakResponse(
                request_id=request_id,
                status="queued",
                message="Added to the experimental API queue; desktop playback is not connected.",
            )

        @self.app.get("/api/queue", response_model=list[QueueItem])
        async def get_queue() -> list[QueueItem]:
            self._prune_queue()
            return self._queue

        @self.app.get("/api/queue/current", response_model=Optional[QueueItem])
        async def get_current() -> QueueItem | None:
            return self._current

        @self.app.post("/api/queue/pause", response_model=None)
        async def pause_queue() -> dict[str, str]:
            self._queue_paused = True
            return {"status": "paused", "message": "Experimental API queue marked paused; desktop playback is unchanged."}

        @self.app.post("/api/queue/resume", response_model=None)
        async def resume_queue() -> dict[str, str]:
            self._queue_paused = False
            return {"status": "resumed", "message": "Experimental API queue marked resumed; desktop playback is unchanged."}

        @self.app.post("/api/queue/clear", response_model=None)
        async def clear_queue() -> dict[str, str]:
            self._queue.clear()
            self._queue_expiry.clear()
            return {"status": "cleared", "message": "Queue cleared"}

        @self.app.post("/api/queue/skip", response_model=None)
        async def skip_queue() -> dict[str, str]:
            if self._current:
                return {"status": "unsupported", "message": "The API cannot interrupt current playback."}
            self._prune_queue()
            if self._queue:
                removed = self._queue.pop(0)
                self._queue_expiry.pop(removed.request_id, None)
                return {"status": "skipped", "message": "Next item removed"}
            return {"status": "idle", "message": "Nothing to skip"}

        @self.app.get("/api/settings", response_model=None)
        async def get_settings() -> _APISettings:
            return self._settings

        @self.app.post("/api/settings", response_model=dict)
        async def update_settings(req: SettingsRequest) -> _APISettings:
            if req.default_volume is not None:
                self._settings["default_volume"] = req.default_volume
            if req.language is not None:
                self._settings["default_language"] = req.language
            if req.source is not None:
                self._settings["default_source"] = req.source
            return self._settings

        @self.app.post("/api/preview", response_model=None)
        async def preview_voice(req: SpeakRequest) -> dict[str, str | int]:
            """Preview a voice without queuing."""
            self._validate_metadata_voice(req)
            return {
                "voice_id": req.voice,
                "status": "preview",
                "text_length": len(req.text),
            }

        @self.app.get("/api/stats", response_model=None)
        async def get_stats() -> dict[str, object]:
            self._prune_queue()
            return {
                "queue_size": len(self._queue),
                "current": self._current.request_id if self._current else None,
                "settings": self._settings,
                "queue_paused": self._queue_paused,
                "playback_connected": False,
                "registered_voices": sum(not _is_imported_voice(v.id) for v in self.registry.get_all_voices()),
            }

        # ─── OBS endpoints ────────────────────────────────────────

        @self.app.get("/obs/status", response_class=HTMLResponse)
        async def obs_status() -> HTMLResponse:
            """Browser Source HTML — shows queue + current speaking."""
            return HTMLResponse(
                content=BROWSER_SOURCE_HTML,
                media_type="text/html; charset=utf-8",
            )

        # ─── Mobile Panel ─────────────────────────────────────────

        @self.app.get("/mobile/panel", response_class=HTMLResponse)
        async def mobile_panel() -> HTMLResponse:
            """Mobile-friendly queue control panel."""
            from pathlib import Path
            panel_path = Path(__file__).resolve().parents[1] / "ui" / "static" / "mobile-panel.html"
            return HTMLResponse(content=panel_path.read_text(encoding="utf-8"), headers={
                "Content-Security-Policy": "frame-ancestors 'none'",
                "Referrer-Policy": "no-referrer",
            })

        @self.app.get("/obs/status/json", response_model=None)
        async def obs_status_json() -> dict[str, object]:
            """Return current OBS status (cached + live)."""
            await self._update_obs_status()
            return {
                "connected": self.obs._connected,
                "current_scene": self.obs.current_scene,
                "scenes": self.obs.scenes_cache,
                "streaming": self._obs_status_cache.get("streaming", False),
                "recording": self._obs_status_cache.get("recording", False),
                "virtualcam": self._obs_status_cache.get("virtualcam", False),
            }

        @self.app.post("/obs/connect", response_model=None)
        async def obs_connect() -> dict[str, bool | str | int]:
            """Connect to OBS WebSocket."""
            connected = await self.obs.connect()
            if connected:
                await self._update_obs_status()
            return {"connected": connected, "host": self.obs.host, "port": self.obs.port}

        @self.app.post("/obs/disconnect", response_model=None)
        async def obs_disconnect() -> dict[str, bool]:
            await self.obs.disconnect()
            self._obs_status_cache = {"connected": False}
            return {"connected": False}

        @self.app.post("/obs/speak", response_model=SpeakResponse)
        async def obs_speak(req: SpeakRequest) -> SpeakResponse:
            """Speak from OBS browser source or Stream Deck."""
            item = self._queue_summary(req)
            request_id = item.request_id
            return SpeakResponse(
                request_id=request_id,
                status="queued",
                message="OBS speak queued in the experimental API queue; desktop playback is not connected.",
            )

        @self.app.post("/obs/hotkey", response_model=None)
        async def obs_hotkey(req: dict[str, object]) -> dict[str, object]:
            """Trigger an OBS hotkey by name."""
            hotkey = req.get("hotkey", "")
            if not hotkey:
                raise HTTPException(status_code=400, detail="hotkey name required")
            if not self.obs._connected:
                raise HTTPException(status_code=503, detail="OBS not connected")
            result = await self.obs.trigger_hotkey(hotkey)
            return {"status": "triggered" if result else "failed", "hotkey": hotkey}

        @self.app.get("/obs/scene/current", response_model=None)
        async def obs_scene_current() -> dict[str, str | bool | None]:
            """Get current OBS scene name (if connected)."""
            if not self.obs._connected:
                return {"scene": None, "connected": False}
            scene = await self.obs.get_current_scene()
            return {"scene": scene, "connected": True}

        @self.app.post("/obs/scene", response_model=None)
        async def obs_scene(req: dict[str, object]) -> dict[str, object]:
            """Switch OBS scene."""
            scene = req.get("scene", "")
            if not scene:
                raise HTTPException(status_code=400, detail="scene name required")
            if not self.obs._connected:
                raise HTTPException(status_code=503, detail="OBS not connected")
            result = await self.obs.switch_scene(scene)
            return {"status": "switched" if result else "failed", "scene": scene}

        @self.app.get("/obs/scenes", response_model=None)
        async def obs_scenes() -> dict[str, object]:
            """List all scenes."""
            if not self.obs._connected:
                return {"scenes": []}
            scenes = await self.obs.get_scenes()
            return {"scenes": [s.get("name") for s in scenes]}

        @self.app.get("/obs/hotkeys", response_model=None)
        async def obs_hotkeys() -> dict[str, object]:
            """List all OBS hotkeys."""
            if not self.obs._connected:
                return {"hotkeys": []}
            hotkeys = await self.obs.get_all_hotkeys()
            return {"hotkeys": hotkeys}

        @self.app.get("/obs/transitions", response_model=None)
        async def obs_transitions() -> dict[str, object]:
            """List available transitions."""
            if not self.obs._connected:
                return {"transitions": []}
            transitions = await self.obs.get_transitions()
            return {"transitions": transitions}

        @self.app.get("/obs/media-sources", response_model=None)
        async def obs_media_sources() -> dict[str, object]:
            """List media sources in all scenes."""
            if not self.obs._connected:
                return {"media_sources": []}
            sources = await self.obs.get_media_sources()
            return {"media_sources": sources}

        @self.app.post("/obs/media/play", response_model=None)
        async def obs_media_play(req: dict[str, object]) -> dict[str, object]:
            """Start a media source."""
            source = req.get("source", "")
            if not source:
                raise HTTPException(status_code=400, detail="source name required")
            if not self.obs._connected:
                raise HTTPException(status_code=503, detail="OBS not connected")
            result = await self.obs.media_play(source)
            return {"status": "started" if result else "failed", "source": source}

        @self.app.post("/obs/media/pause", response_model=None)
        async def obs_media_pause(req: dict[str, object]) -> dict[str, object]:
            """Pause a media source."""
            source = req.get("source", "")
            if not source:
                raise HTTPException(status_code=400, detail="source name required")
            if not self.obs._connected:
                raise HTTPException(status_code=503, detail="OBS not connected")
            result = await self.obs.media_pause(source)
            return {"status": "paused" if result else "failed", "source": source}

        @self.app.post("/obs/media/stop", response_model=None)
        async def obs_media_stop(req: dict[str, object]) -> dict[str, object]:
            """Stop a media source."""
            source = req.get("source", "")
            if not source:
                raise HTTPException(status_code=400, detail="source name required")
            if not self.obs._connected:
                raise HTTPException(status_code=503, detail="OBS not connected")
            result = await self.obs.media_stop(source)
            return {"status": "stopped" if result else "failed", "source": source}

        @self.app.post("/obs/media/volume", response_model=None)
        async def obs_media_volume(req: dict[str, object]) -> dict[str, object]:
            """Set media source volume (0.0-1.0)."""
            source = req.get("source", "")
            volume = req.get("volume", 1.0)
            if not source:
                raise HTTPException(status_code=400, detail="source name required")
            if not self.obs._connected:
                raise HTTPException(status_code=503, detail="OBS not connected")
            result = await self.obs.set_media_volume(source, volume)
            return {"status": "set" if result else "failed", "source": source, "volume": volume}

        @self.app.post("/obs/trigger-hotkey", response_model=None)
        async def obs_trigger_hotkey(req: dict[str, object]) -> dict[str, object]:
            """Trigger an OBS hotkey by name."""
            return await obs_hotkey(req)

        @self.app.get("/obs/trigger-list", response_model=None)
        async def obs_trigger_list() -> dict[str, list[dict[str, object]]]:
            """List trigger metadata without echoing action inputs."""
            return {"triggers": [
                {"id": trigger.id, "name": trigger.name, "event": trigger.event.value,
                 "actions": [{"action": action.action.value} for action in trigger.actions],
                 "enabled": trigger.enabled, "cooldown": trigger.cooldown}
                for trigger in self.trigger_engine.triggers.values()
            ]}

        @self.app.post("/obs/trigger/add", response_model=None)
        async def obs_trigger_add(req: TriggerRequest) -> dict[str, bool]:
            """Add a bounded trigger definition."""
            if req.id in self.trigger_engine.triggers:
                raise HTTPException(status_code=409, detail="A trigger with this ID already exists")
            if len(self.trigger_engine.triggers) >= _MAX_TRIGGERS:
                raise HTTPException(status_code=409, detail="Too many OBS triggers")
            trigger = OBSTrigger(
                id=req.id, name=req.name, event=req.event,
                actions=[OBSAction(action.action, action.params) for action in req.actions],
                enabled=req.enabled, cooldown=req.cooldown, condition=req.condition,
            )
            return {"ok": self.trigger_engine.add_trigger(trigger)}

        @self.app.post("/obs/trigger/remove", response_model=None)
        async def obs_trigger_remove(req: dict[str, object]) -> dict[str, bool]:
            """Remove a trigger."""
            tid = req.get("id", "")
            if not tid:
                raise HTTPException(status_code=400, detail="id required")
            ok = self.trigger_engine.remove_trigger(tid)
            return {"ok": ok}

        # ─── Instance Management endpoints ────────────────────────

        @self.app.get("/instances", response_model=list[dict])
        async def list_instances() -> list[dict[str, object]]:
            """List all TTS instances and their status."""
            return [self._public_instance(status) for status in self.instance_manager.get_all_statuses()]

        @self.app.get("/instances/available", response_model=None)
        async def available_instances() -> dict[str, object]:
            """List instances that can speak (idle)."""
            available = [self._public_instance(s) for s in self.instance_manager.get_all_statuses()
                         if s["enabled"] and s["state"] == "idle"]
            return {"count": len(available), "instances": available}

        @self.app.post("/instances/create", response_model=dict)
        async def create_instance(req: InstanceCreateRequest) -> dict[str, object]:
            """Create a new TTS instance."""
            source_map = {
                "edge": VoiceSource.EDGE,
                "piper": VoiceSource.PIPER,
                "kokoro": VoiceSource.KOKORO,
                "silero": VoiceSource.SILERO,
            }
            _validate_silero_route(req.source, req.voice_id, req.speed)
            priority_map = {
                "low": InstancePriority.LOW,
                "normal": InstancePriority.NORMAL,
                "high": InstancePriority.HIGH,
            }
            try:
                inst = self.instance_manager.create_instance(
                    name=req.name,
                    voice_id=req.voice_id,
                    source=source_map[req.source],
                    volume=req.volume,
                    speed=req.speed,
                    priority=priority_map[req.priority],
                    language=req.language,
                )
                return self._public_instance(inst.get_status())
            except RuntimeError as e:
                raise HTTPException(status_code=409, detail=str(e))

        @self.app.get("/instances/{instance_id}", response_model=dict)
        async def get_instance(instance_id: str) -> dict[str, object]:
            """Get details for a specific TTS instance."""
            inst = self.instance_manager.get_instance(instance_id)
            if not inst:
                raise HTTPException(status_code=404, detail="Instance not found")
            return self._public_instance(inst.get_status())

        @self.app.put("/instances/{instance_id}", response_model=dict)
        async def update_instance(instance_id: str, req: InstanceUpdateRequest) -> dict[str, object]:
            """Update an existing TTS instance's configuration."""
            inst = self.instance_manager.get_instance(instance_id)
            if not inst:
                raise HTTPException(status_code=404, detail="Instance not found")
            _validate_silero_route(inst.config.source, req.voice_id or inst.config.voice_id,
                                   req.speed if req.speed is not None else inst.config.speed)
            if req.voice_id is not None:
                inst.config.voice_id = req.voice_id
            if req.volume is not None:
                inst.config.volume = req.volume
            if req.speed is not None:
                inst.config.speed = req.speed
            if req.enabled is not None:
                inst.config.enabled = req.enabled
                if not req.enabled:
                    inst.stop()
            return self._public_instance(inst.get_status())

        @self.app.delete("/instances/{instance_id}", response_model=dict)
        async def delete_instance(instance_id: str) -> dict[str, bool | str]:
            """Remove a TTS instance."""
            ok = self.instance_manager.remove_instance(instance_id)
            if not ok:
                raise HTTPException(status_code=404, detail="Instance not found")
            return {"ok": True, "instance_id": instance_id}

        @self.app.post(
            "/instances/speak", response_class=Response,
            responses={200: {"content": {"audio/wav": {}}, "description": "Synthesized WAV"}},
        )
        async def speak_with_instance(req: SpeakRequest) -> Response:
            """Synthesize and return audio. Does not play it on the desktop."""
            request_id = str(uuid.uuid4())[:8]
            source_map = {
                "edge": VoiceSource.EDGE,
                "piper": VoiceSource.PIPER,
                "kokoro": VoiceSource.KOKORO,
                "silero": VoiceSource.SILERO,
            }
            source = source_map.get(req.source if req.source is not None else "piper")
            if source is None:
                raise HTTPException(status_code=422, detail="Unknown TTS engine")
            _validate_silero_route(source, req.voice)
            if source == VoiceSource.SILERO and (not req.text.strip() or len(req.text) > SILERO_MAX_TEXT):
                raise HTTPException(status_code=422, detail="Invalid text length for Silero")
            if len(self._synthesis) >= _MAX_SYNTH:
                raise HTTPException(status_code=503, detail="Local synthesis is busy")
            job = asyncio.create_task(self.instance_manager.speak(
                text=req.text, voice_id=req.voice, source=source, volume=req.volume,
                priority=InstancePriority(req.priority), instance_id=req.instance_id, temporary=True,
            ))
            self._synthesis.add(job)
            job.add_done_callback(self._finish_synthesis)
            try:
                # A timed-out request retains the slot until the running job exits.
                audio = await asyncio.wait_for(asyncio.shield(job), timeout=_SYNTH_SECONDS)
            except TimeoutError:
                raise HTTPException(status_code=504, detail="Local synthesis timed out") from None
            except PerformanceUnavailable:
                raise HTTPException(status_code=409, detail={
                    "code": "performance_device_unavailable",
                    "message": "Select an available compute device in Settings → Performance.",
                }) from None
            except SileroNotReadyError:
                raise HTTPException(status_code=409, detail={
                    "code": "silero_model_not_ready",
                    "message": "Install Silero RU in the desktop voice catalog, then retry.",
                }) from None
            except KokoroModelNotReady:
                raise HTTPException(status_code=409, detail={
                    "code": "kokoro_model_not_ready",
                    "message": "Install the package for this Kokoro voice in the desktop voice catalog, then retry.",
                }) from None
            except PiperModelNotReady:
                raise HTTPException(status_code=409, detail={
                    "code": "piper_model_not_ready",
                    "message": "Install or repair the selected Piper voice in the desktop voice catalog, then retry.",
                }) from None
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="Invalid TTS engine, voice or instance") from exc
            except Exception:
                logger.warning("Instance synthesis failed (id=%s)", request_id)
                raise HTTPException(status_code=502, detail="TTS synthesis failed") from None
            if audio is None:
                raise HTTPException(status_code=409, detail="Requested TTS instance is busy or no capacity remains")
            if len(audio) > _MAX_AUDIO_BYTES:
                raise HTTPException(status_code=502, detail="Audio output is too large")
            if audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
                raise HTTPException(status_code=502, detail="TTS did not return WAV audio")
            return Response(content=audio, media_type="audio/wav", headers={
                "X-Request-ID": request_id,
                "Cache-Control": "no-store",
            })

        # ─── Stream Deck endpoints ────────────────────────────────

        @self.app.get("/deck/status", response_model=None)
        async def deck_status() -> dict[str, object]:
            """Return Stream Deck device status."""
            return {
                "connected": self.deck.connected,
                "device": {
                    "type": self.deck.device_state.device_type,
                    "keys": self.deck.device_state.total_keys,
                },
            }

        @self.app.post("/deck/connect", response_model=None)
        async def deck_connect() -> dict[str, bool]:
            """Connect to Stream Deck device."""
            ok = await self.deck.connect()
            if ok:
                self._setup_streamdeck()
            return {"connected": ok}

        @self.app.post("/deck/disconnect", response_model=None)
        async def deck_disconnect() -> dict[str, bool]:
            """Disconnect from Stream Deck."""
            await self.deck.disconnect()
            if self._deck_handler:
                self._deck_handler = None
            return {"connected": False}

        @self.app.get("/deck/layout", response_model=None)
        async def deck_layout() -> dict[str, object]:
            """Get current key layout."""
            return {
                "layout": self.deck._layout.value,
                "keys": [
                    {"key": k.key_index, "label": k.label, "action": k.action.value if k.action else None}
                    for k in self.deck.key_states
                ],
            }

        @self.app.post("/deck/layout/switch", response_model=None)
        async def deck_layout_switch(req: dict[str, object]) -> dict[str, str | int]:
            """Switch to a different key layout (obs_control | tts_queue | mixed)."""
            layout_name = req.get("layout", "mixed")
            try:
                layout = DeckLayout(layout_name)
                self.deck.apply_layout(layout)
                return {"layout": layout.value, "keys": len(self.deck.key_states)}
            except ValueError:
                raise HTTPException(status_code=400, detail=f"Unknown layout: {layout_name}")

        @self.app.post("/deck/flash", response_model=None)
        async def deck_flash(req: DeckFlashRequest) -> dict[str, bool]:
            """Flash a key for feedback, without overlapping HTTP jobs."""
            if req.key >= len(self.deck.key_states):
                raise HTTPException(status_code=422, detail="Unknown key")
            now = time.monotonic()
            if now < self._deck_flash_ready:
                raise HTTPException(status_code=409, detail="Key feedback is busy")
            ok = self.deck.flash_key(req.key, req.times)
            if ok:
                self._deck_flash_ready = now + 0.4 * req.times
            return {"ok": ok}

        @self.app.post("/deck/key-image", include_in_schema=False, response_model=None)
        async def deck_key_image() -> NoReturn:
            raise HTTPException(status_code=501, detail="Setting key images over HTTP is unavailable")

        @self.app.post("/deck/key-label", response_model=None)
        async def deck_key_label(req: DeckLabelRequest) -> dict[str, str | bool | int]:
            if req.key >= len(self.deck.key_states):
                raise HTTPException(status_code=422, detail="Unknown key")
            self.deck.set_key_label(req.key, req.label)
            return {"ok": True, "key": req.key, "label": req.label}

        @self.app.get("/deck/keys", response_model=None)
        async def deck_keys() -> dict[str, object]:
            """Get all key states."""
            return {
                "keys": [
                    {
                        "key": k.key_index,
                        "label": k.label,
                        "action": k.action.value if k.action else None,
                        "has_image": k.image_path is not None,
                        "color": k.color,
                    }
                    for k in self.deck.key_states
                ]
            }

    async def run(self, host: str = "127.0.0.1", port: int = 8080) -> None:
        """Run the API server (blocking)."""
        import uvicorn
        config = local_uvicorn_config(self.app, host, port)
        server = uvicorn.Server(config)
        await server.serve()

    def run_sync(self, host: str = "127.0.0.1", port: int = 8080) -> Thread:
        """Run the API server (non-blocking via thread)."""
        import threading
        require_loopback_bind(host)

        async def _run() -> None:
            await self.run(host, port)

        thread = threading.Thread(target=lambda: asyncio.run(_run()), daemon=True)
        thread.start()
        return thread


if __name__ == "__main__":
    raise SystemExit("Start the experimental loopback API with: python -m lindoma.cli --headless")
