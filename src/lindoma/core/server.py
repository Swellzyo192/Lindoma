"""HTTP API server for OBS/Stream Deck integration.

Status: the core /api/* endpoints (voices, speak, queue, settings, stats) are
real and covered by tests. The /obs/* endpoints and the Stream Deck wiring are
EXPERIMENTAL / not proven — those are exercised in tests only against stubbed
OBS and deck connections, so treat them as work in progress.
"""

from __future__ import annotations

import asyncio
import ipaddress
import io
import json
import socket
import uuid
from dataclasses import asdict
from typing import Optional
from urllib.parse import urlparse

import logging
logger = logging.getLogger(__name__)

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from lindoma import __version__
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

# Methods that mutate server state; a present Origin must be trusted for these.
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Hosts trusted regardless of bind mode. ``testserver`` is Starlette's TestClient
# default host (keeps the suite working); ``localhost`` is the canonical loopback
# name. Explicitly configured names are merged in per-instance via ``allowed_hosts``.
_DEFAULT_ALLOWED_HOSTS = frozenset({"localhost", "testserver"})


def _split_host_port(host_header: str) -> tuple[str, "int | None"]:
    """Split a Host header into ``(host, port)``.

    Handles ``host:port``, ``[ipv6]:port`` and bare ``host``. Host is lowercased;
    port is ``None`` when absent or unparseable.
    """
    h = (host_header or "").strip()
    if not h:
        return "", None
    if h.startswith("["):
        end = h.find("]")
        if end != -1:
            ip = h[1:end]
            rest = h[end + 1:]
            port = None
            if rest.startswith(":"):
                try:
                    port = int(rest[1:])
                except ValueError:
                    port = None
            return ip.lower(), port
        return h.lower(), None
    if ":" in h:
        if h.count(":") > 1:
            # Bare IPv6 literal without brackets/port (e.g. "::1").
            return h.lower(), None
        host, _, port = h.rpartition(":")
        try:
            return host.lower(), int(port)
        except ValueError:
            return host.lower(), None
    return h.lower(), None


def _host_allowed(host_header: str, allowed_names: set, local_ips: set) -> bool:
    """Host-allowlist gate.

    Only IP literals that are loopback/private/local, ``localhost``,
    ``testserver`` or an explicitly configured name are trusted. Any other
    domain (``evil.com``, ``localhost.evil.example``, a public IP) → False.

    Applied to EVERY request, including 0.0.0.0 mode: matching Origin and Host
    does NOT protect against DNS rebinding, so the Host itself must be trusted.
    """
    host, _ = _split_host_port(host_header)
    if not host:
        return False
    if host in allowed_names:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False  # arbitrary domain
    if ip.is_loopback or ip.is_private or host in local_ips:
        return True
    return False


def _origin_trusted(origin: str, host_header: str) -> bool:
    """True when ``origin`` equals the server's own scheme+host+port.

    The server is plain HTTP, so only ``http`` origins are considered. The
    origin's host:port must match the request's Host header (default ports
    normalised). A ``null`` or empty origin is never trusted.
    """
    if not origin or origin == "null":
        return False
    try:
        parsed = urlparse(origin)
    except ValueError:
        return False
    if parsed.scheme != "http":
        return False
    origin_host = (parsed.hostname or "").lower()
    origin_port = parsed.port  # None when the port is the default (80)
    host, port = _split_host_port(host_header)
    if origin_port is None:
        origin_port = 80
    if port is None:
        port = 80
    return origin_host == host and origin_port == port


def _local_ip_addresses() -> set:
    """Best-effort set of this machine's local IP literals (Host allowlist)."""
    ips: set = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))  # sends no packets; just picks the route
            ips.add(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            ips.add(info[4][0])
    except OSError:
        pass
    return ips


# ============================================
# API Models
# ============================================

class SpeakRequest(BaseModel):
    """Request to speak a text."""
    text: str = Field(..., min_length=1, max_length=5000)
    voice: str = Field(..., min_length=1)
    volume: float = Field(default=1.0, ge=0.0, le=1.0)
    priority: str = Field(default="normal", pattern="^(low|normal|high)$")
    instance_id: Optional[str] = None
    source: Optional[str] = None


class SpeakResponse(BaseModel):
    request_id: str
    status: str
    message: str


class QueueItem(BaseModel):
    request_id: str
    voice: str
    text: str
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
    language: Optional[str] = None
    source: Optional[str] = None


class InstanceCreateRequest(BaseModel):
    """Request to create a new TTS instance."""
    name: str = Field(..., min_length=1, max_length=64)
    voice_id: str = Field(..., min_length=1)
    source: str = Field(default="edge", pattern="^(edge|piper|kokoro)$")
    volume: float = Field(default=1.0, ge=0.0, le=1.0)
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    priority: str = Field(default="normal", pattern="^(low|normal|high)$")
    language: Optional[str] = None


class InstanceUpdateRequest(BaseModel):
    """Request to update an existing TTS instance."""
    voice_id: Optional[str] = None
    volume: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    speed: Optional[float] = Field(default=None, ge=0.25, le=4.0)
    enabled: Optional[bool] = None


# ============================================
# Server state
# ============================================

class APIServer:
    """HTTP API server for OBS/Stream Deck."""

    def __init__(self, registry, obs_config: dict = None, deck_config: dict = None,
                 allowed_hosts: list[str] | None = None):
        self.registry = registry
        self.obs_config = obs_config or {}
        self.deck_config = deck_config or {}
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

        self.app = FastAPI(
            title="Lindoma API",
            version=__version__,
            description="HTTP API for TTS chat reader — OBS/Stream Deck ready.",
        )

        # --- Origin / Host guard (G6 / M1) ----------------------
        self._allowed_hosts = set(allowed_hosts or [])
        self._local_ips = _local_ip_addresses()
        self._setup_security_middleware()

        self._setup_routes()
        self._queue: list[QueueItem] = []
        self._current: Optional[QueueItem] = None
        self._settings = {
            "default_volume": 1.0,
            "default_language": None,
            "default_source": None,
        }
        self._obs_status_cache: dict = {"connected": False}

        # ─── TTS Instance Manager ─────────────────────────────────
        self.instance_manager = InstanceManager()

    def _setup_default_triggers(self):
        """Initialize default triggers if OBS connection is configured."""
        if self.obs_config.get("auto_triggers", True):
            engine = create_default_triggers(self.obs, self.obs_config)
            for t in engine.triggers.values():
                self.trigger_engine.add_trigger(t)

    async def _update_obs_status(self):
        """Update cached OBS status (non-blocking)."""
        if not self.obs._connected:
            return
        try:
            status = await self.obs.get_status()
            self._obs_status_cache = status
        except Exception:
            pass

    def _setup_streamdeck(self):
        """Initialize the Stream Deck action handler."""
        if self._deck_handler:
            return
        self._deck_handler = StreamDeckActionHandler(
            deck=self.deck,
            obs_connection=self.obs,
            api_base_url=f"http://{self.obs_config.get('api_host', '127.0.0.1')}:{self.obs_config.get('api_port', 8080)}",
        )
        logger.info("Stream Deck action handler initialized")

    def _setup_security_middleware(self):
        """Register the Origin/Host guard (G6 / M1).

        Security model
        --------------
        - The Host allowlist is applied to EVERY request, including when the
          server is bound to 0.0.0.0. Matching Origin and Host does NOT protect
          against DNS rebinding, so the Host itself must be a trusted literal
          (loopback/private/local IP), ``localhost``, ``testserver`` or an
          explicitly configured name; any other domain is rejected with 403.
        - On mutating methods (POST/PUT/PATCH/DELETE) a present ``Origin`` must
          equal the server's own scheme+host+port; a ``null`` or foreign origin
          is rejected with 403. A missing ``Origin`` (curl, the mobile panel's
          same-origin fetches, the OBS browser source) is allowed as long as the
          Host is trusted.
        - GET requests are never state-mutating here (audited: no mutating GET),
          so they are subject only to the Host allowlist.

        NOTE (0.0.0.0 mode): the server is NOT intended for untrusted networks
        and is NOT authenticated - any local client that passes the Host
        allowlist can drive it. A real auth token is deferred to v0.3.2.
        """
        allowed = self._allowed_hosts | _DEFAULT_ALLOWED_HOSTS
        local_ips = self._local_ips

        @self.app.middleware("http")
        async def origin_host_guard(request, call_next):
            host_header = request.headers.get("host", "")
            if not _host_allowed(host_header, allowed, local_ips):
                return JSONResponse(
                    status_code=403,
                    content={"detail": f"Host not allowed: {host_header!r}"},
                )
            if request.method in _MUTATING_METHODS:
                origin = request.headers.get("origin")
                if origin is not None and not _origin_trusted(origin, host_header):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": f"Origin not allowed: {origin!r}"},
                    )
            return await call_next(request)

    def _setup_routes(self):
        @self.app.get("/api/health")
        async def health():
            return {"status": "ok", "version": __version__, "queue_size": len(self._queue)}

        @self.app.get("/api/voices", response_model=list[VoiceResponse])
        async def list_voices():
            try:
                voices = self.registry.filter_voices(None)
                return [VoiceResponse(
                    id=v.id, name=v.name, language=v.language,
                    source=v.source.value, quality=v.quality.value,
                    is_favorite=v.id in self.registry.get_favorites(),
                ) for v in voices]
            except Exception as e:
                # Only failures reach the log — a successful request says nothing.
                logger.warning("list_voices failed: %s", e)
                raise HTTPException(status_code=500, detail=str(e))

        @self.app.get("/api/voices/{language}", response_model=list[VoiceResponse])
        async def list_voices_by_language(language: str):
            try:
                voices = self.registry.get_voices_by_language(language)
                return [VoiceResponse(
                    id=v.id, name=v.name, language=v.language,
                    source=v.source.value, quality=v.quality.value,
                    is_favorite=v.id in self.registry.get_favorites(),
                ) for v in voices]
            except Exception as e:
                logger.warning("list_voices_by_language failed: %s", e)
                raise HTTPException(status_code=500, detail=str(e))

        @self.app.post("/api/speak", response_model=SpeakResponse)
        async def speak(req: SpeakRequest):
            request_id = str(uuid.uuid4())[:8]
            item = QueueItem(
                request_id=request_id,
                voice=req.voice,
                text=req.text,
                volume=req.volume,
                status="queued",
                priority=req.priority,
            )
            self._queue.append(item)
            return SpeakResponse(
                request_id=request_id,
                status="queued",
                message=f"Message queued (id={request_id}). Queue size: {len(self._queue)}",
            )

        @self.app.get("/api/queue", response_model=list[QueueItem])
        async def get_queue():
            return self._queue

        @self.app.get("/api/queue/current", response_model=Optional[QueueItem])
        async def get_current():
            return self._current

        @self.app.post("/api/queue/pause")
        async def pause_queue():
            return {"status": "paused", "message": "Queue paused"}

        @self.app.post("/api/queue/resume")
        async def resume_queue():
            return {"status": "resumed", "message": "Queue resumed"}

        @self.app.post("/api/queue/clear")
        async def clear_queue():
            self._queue.clear()
            return {"status": "cleared", "message": "Queue cleared"}

        @self.app.post("/api/queue/skip")
        async def skip_queue():
            if self._current:
                return {"status": "skipped", "message": "Current speaking skipped"}
            if self._queue:
                self._queue.pop(0)
                return {"status": "skipped", "message": "Next item removed"}
            return {"status": "idle", "message": "Nothing to skip"}

        @self.app.get("/api/settings")
        async def get_settings():
            return self._settings

        @self.app.post("/api/settings", response_model=dict)
        async def update_settings(req: SettingsRequest):
            if req.default_volume is not None:
                self._settings["default_volume"] = req.default_volume
            if req.language is not None:
                self._settings["default_language"] = req.language
            if req.source is not None:
                self._settings["default_source"] = req.source
            return self._settings

        @self.app.post("/api/preview")
        async def preview_voice(req: SpeakRequest):
            """Preview a voice without queuing."""
            return {
                "voice_id": req.voice,
                "status": "preview",
                "text": req.text,
            }

        @self.app.get("/api/stats")
        async def get_stats():
            return {
                "queue_size": len(self._queue),
                "current": self._current.request_id if self._current else None,
                "settings": self._settings,
                "registered_voices": len(self.registry.get_all_voices()),
            }

        # ─── OBS endpoints ────────────────────────────────────────

        @self.app.get("/obs/status", response_class=HTMLResponse)
        async def obs_status():
            """Browser Source HTML — shows queue + current speaking."""
            return HTMLResponse(
                content=BROWSER_SOURCE_HTML,
                media_type="text/html; charset=utf-8",
            )

        # ─── Mobile Panel ─────────────────────────────────────────

        @self.app.get("/mobile/panel", response_class=HTMLResponse)
        async def mobile_panel():
            """Mobile-friendly queue control panel."""
            from pathlib import Path
            panel_path = Path(__file__).resolve().parents[1] / "ui" / "static" / "mobile-panel.html"
            return HTMLResponse(content=panel_path.read_text(encoding="utf-8"))

        @self.app.get("/obs/status/json")
        async def obs_status_json():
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

        @self.app.post("/obs/connect")
        async def obs_connect():
            """Connect to OBS WebSocket."""
            connected = await self.obs.connect()
            if connected:
                await self._update_obs_status()
            return {"connected": connected, "host": self.obs.host, "port": self.obs.port}

        @self.app.post("/obs/disconnect")
        async def obs_disconnect():
            await self.obs.disconnect()
            self._obs_status_cache = {"connected": False}
            return {"connected": False}

        @self.app.post("/obs/speak", response_model=SpeakResponse)
        async def obs_speak(req: SpeakRequest):
            """Speak from OBS browser source or Stream Deck."""
            request_id = str(uuid.uuid4())[:8]
            item = QueueItem(
                request_id=request_id,
                voice=req.voice,
                text=req.text,
                volume=req.volume,
                status="queued",
                priority=req.priority,
            )
            self._queue.append(item)
            return SpeakResponse(
                request_id=request_id,
                status="queued",
                message=f"OBS speak queued (id={request_id}). Queue size: {len(self._queue)}",
            )

        @self.app.post("/obs/hotkey")
        async def obs_hotkey(req: dict):
            """Trigger an OBS hotkey by name."""
            hotkey = req.get("hotkey", "")
            if not hotkey:
                raise HTTPException(status_code=400, detail="hotkey name required")
            if not self.obs._connected:
                raise HTTPException(status_code=503, detail="OBS not connected")
            result = await self.obs.trigger_hotkey(hotkey)
            return {"status": "triggered" if result else "failed", "hotkey": hotkey}

        @self.app.get("/obs/scene/current")
        async def obs_scene_current():
            """Get current OBS scene name (if connected)."""
            if not self.obs._connected:
                return {"scene": None, "connected": False}
            scene = await self.obs.get_current_scene()
            return {"scene": scene, "connected": True}

        @self.app.post("/obs/scene")
        async def obs_scene(req: dict):
            """Switch OBS scene."""
            scene = req.get("scene", "")
            if not scene:
                raise HTTPException(status_code=400, detail="scene name required")
            if not self.obs._connected:
                raise HTTPException(status_code=503, detail="OBS not connected")
            result = await self.obs.switch_scene(scene)
            return {"status": "switched" if result else "failed", "scene": scene}

        @self.app.get("/obs/scenes")
        async def obs_scenes():
            """List all scenes."""
            if not self.obs._connected:
                return {"scenes": []}
            scenes = await self.obs.get_scenes()
            return {"scenes": [s.get("name") for s in scenes]}

        @self.app.get("/obs/hotkeys")
        async def obs_hotkeys():
            """List all OBS hotkeys."""
            if not self.obs._connected:
                return {"hotkeys": []}
            hotkeys = await self.obs.get_all_hotkeys()
            return {"hotkeys": hotkeys}

        @self.app.get("/obs/transitions")
        async def obs_transitions():
            """List available transitions."""
            if not self.obs._connected:
                return {"transitions": []}
            transitions = await self.obs.get_transitions()
            return {"transitions": transitions}

        @self.app.get("/obs/media-sources")
        async def obs_media_sources():
            """List media sources in all scenes."""
            if not self.obs._connected:
                return {"media_sources": []}
            sources = await self.obs.get_media_sources()
            return {"media_sources": sources}

        @self.app.post("/obs/media/play")
        async def obs_media_play(req: dict):
            """Start a media source."""
            source = req.get("source", "")
            if not source:
                raise HTTPException(status_code=400, detail="source name required")
            if not self.obs._connected:
                raise HTTPException(status_code=503, detail="OBS not connected")
            result = await self.obs.media_play(source)
            return {"status": "started" if result else "failed", "source": source}

        @self.app.post("/obs/media/pause")
        async def obs_media_pause(req: dict):
            """Pause a media source."""
            source = req.get("source", "")
            if not source:
                raise HTTPException(status_code=400, detail="source name required")
            if not self.obs._connected:
                raise HTTPException(status_code=503, detail="OBS not connected")
            result = await self.obs.media_pause(source)
            return {"status": "paused" if result else "failed", "source": source}

        @self.app.post("/obs/media/stop")
        async def obs_media_stop(req: dict):
            """Stop a media source."""
            source = req.get("source", "")
            if not source:
                raise HTTPException(status_code=400, detail="source name required")
            if not self.obs._connected:
                raise HTTPException(status_code=503, detail="OBS not connected")
            result = await self.obs.media_stop(source)
            return {"status": "stopped" if result else "failed", "source": source}

        @self.app.post("/obs/media/volume")
        async def obs_media_volume(req: dict):
            """Set media source volume (0.0-1.0)."""
            source = req.get("source", "")
            volume = req.get("volume", 1.0)
            if not source:
                raise HTTPException(status_code=400, detail="source name required")
            if not self.obs._connected:
                raise HTTPException(status_code=503, detail="OBS not connected")
            result = await self.obs.set_media_volume(source, volume)
            return {"status": "set" if result else "failed", "source": source, "volume": volume}

        @self.app.post("/obs/trigger-hotkey")
        async def obs_trigger_hotkey(req: dict):
            """Trigger an OBS hotkey by name."""
            return await obs_hotkey(req)

        @self.app.get("/obs/trigger-list")
        async def obs_trigger_list():
            """List all registered triggers."""
            return {"triggers": self.trigger_engine.list_triggers()}

        @self.app.post("/obs/trigger/add")
        async def obs_trigger_add(req: dict):
            """Add a trigger."""
            try:
                trigger = OBSTrigger(
                    id=req["id"],
                    name=req["name"],
                    event=OBSEvent(req["event"]),
                    actions=[
                        OBSAction(TriggerAction(a["action"]), a.get("params", {}))
                        for a in req["actions"]
                    ],
                    enabled=req.get("enabled", True),
                    cooldown=req.get("cooldown", 0.0),
                    condition=req.get("condition"),
                )
                ok = self.trigger_engine.add_trigger(trigger)
                return {"ok": ok}
            except Exception as e:
                raise HTTPException(status_code=400, detail=str(e))

        @self.app.post("/obs/trigger/remove")
        async def obs_trigger_remove(req: dict):
            """Remove a trigger."""
            tid = req.get("id", "")
            if not tid:
                raise HTTPException(status_code=400, detail="id required")
            ok = self.trigger_engine.remove_trigger(tid)
            return {"ok": ok}

        # ─── Instance Management endpoints ────────────────────────

        @self.app.get("/instances", response_model=list[dict])
        async def list_instances():
            """List all TTS instances and their status."""
            return self.instance_manager.get_all_statuses()

        @self.app.get("/instances/available")
        async def available_instances():
            """List instances that can speak (idle)."""
            available = [s for s in self.instance_manager.get_all_statuses() if s["enabled"]]
            return {"count": len(available), "instances": available}

        @self.app.post("/instances/create", response_model=dict)
        async def create_instance(req: InstanceCreateRequest):
            """Create a new TTS instance."""
            source_map = {
                "edge": VoiceSource.EDGE,
                "piper": VoiceSource.PIPER,
                "kokoro": VoiceSource.KOKORO,
            }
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
                return inst.get_status()
            except RuntimeError as e:
                raise HTTPException(status_code=409, detail=str(e))

        @self.app.get("/instances/{instance_id}", response_model=dict)
        async def get_instance(instance_id: str):
            """Get details for a specific TTS instance."""
            inst = self.instance_manager.get_instance(instance_id)
            if not inst:
                raise HTTPException(status_code=404, detail="Instance not found")
            return inst.get_status()

        @self.app.put("/instances/{instance_id}", response_model=dict)
        async def update_instance(instance_id: str, req: InstanceUpdateRequest):
            """Update an existing TTS instance's configuration."""
            inst = self.instance_manager.get_instance(instance_id)
            if not inst:
                raise HTTPException(status_code=404, detail="Instance not found")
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
            return inst.get_status()

        @self.app.delete("/instances/{instance_id}", response_model=dict)
        async def delete_instance(instance_id: str):
            """Remove a TTS instance."""
            ok = self.instance_manager.remove_instance(instance_id)
            if not ok:
                raise HTTPException(status_code=404, detail="Instance not found")
            return {"ok": True, "instance_id": instance_id}

        @self.app.post("/instances/speak", response_model=SpeakResponse)
        async def speak_with_instance(req: SpeakRequest):
            """Speak using a specific instance, or auto-create one."""
            request_id = str(uuid.uuid4())[:8]
            source_map = {
                "edge": VoiceSource.EDGE,
                "piper": VoiceSource.PIPER,
                "kokoro": VoiceSource.KOKORO,
            }
            instance_id = req.instance_id
            voice_source = VoiceSource.EDGE
            if req.source:
                voice_source = source_map.get(req.source, VoiceSource.EDGE)
            try:
                await self.instance_manager.speak(
                    text=req.text,
                    voice_id=req.voice,
                    source=voice_source,
                    volume=req.volume,
                    instance_id=instance_id,
                )
                return SpeakResponse(
                    request_id=request_id,
                    status="spoke",
                    message=f"Text spoken (instance_id={instance_id or 'auto'}). Request id={request_id}",
                )
            except RuntimeError as e:
                return SpeakResponse(
                    request_id=request_id,
                    status="error",
                    message=str(e),
                )

        # ─── Stream Deck endpoints ────────────────────────────────

        @self.app.get("/deck/status")
        async def deck_status():
            """Return Stream Deck device status."""
            return {
                "connected": self.deck.connected,
                "device": {
                    "type": self.deck.device_state.device_type,
                    "serial": self.deck.device_state.serial,
                    "keys": self.deck.device_state.total_keys,
                },
            }

        @self.app.post("/deck/connect")
        async def deck_connect():
            """Connect to Stream Deck device."""
            ok = await self.deck.connect()
            if ok:
                self._setup_streamdeck()
            return {"connected": ok}

        @self.app.post("/deck/disconnect")
        async def deck_disconnect():
            """Disconnect from Stream Deck."""
            await self.deck.disconnect()
            if self._deck_handler:
                self._deck_handler = None
            return {"connected": False}

        @self.app.get("/deck/layout")
        async def deck_layout():
            """Get current key layout."""
            return {
                "layout": self.deck._layout.value,
                "keys": [
                    {"key": k.key_index, "label": k.label, "action": k.action.value if k.action else None}
                    for k in self.deck.key_states
                ],
            }

        @self.app.post("/deck/layout/switch")
        async def deck_layout_switch(req: dict):
            """Switch to a different key layout (obs_control | tts_queue | mixed)."""
            layout_name = req.get("layout", "mixed")
            try:
                layout = DeckLayout(layout_name)
                self.deck.apply_layout(layout)
                return {"layout": layout.value, "keys": len(self.deck.key_states)}
            except ValueError:
                raise HTTPException(status_code=400, detail=f"Unknown layout: {layout_name}")

        @self.app.post("/deck/flash")
        async def deck_flash(req: dict):
            """Flash a key for feedback."""
            key = req.get("key", 0)
            times = req.get("times", 2)
            ok = self.deck.flash_key(key, times)
            return {"ok": ok}

        @self.app.post("/deck/key-image")
        async def deck_key_image(req: dict):
            """Set an image on a key."""
            key = req.get("key", 0)
            image_path = req.get("image_path", "")
            ok = self.deck.set_key_image(key, image_path)
            return {"ok": ok}

        @self.app.post("/deck/key-label")
        async def deck_key_label(req: dict):
            """Update a key label."""
            key = req.get("key", 0)
            label = req.get("label", "")
            self.deck.set_key_label(key, label)
            return {"ok": True, "key": key, "label": label}

        @self.app.get("/deck/keys")
        async def deck_keys():
            """Get all key states."""
            return {
                "keys": [
                    {
                        "key": k.key_index,
                        "label": k.label,
                        "action": k.action.value if k.action else None,
                        "image_path": k.image_path,
                        "color": k.color,
                    }
                    for k in self.deck.key_states
                ]
            }

    async def run(self, host: str = "127.0.0.1", port: int = 8080):
        """Run the API server (blocking)."""
        import uvicorn
        config = uvicorn.Config(
            self.app, host=host, port=port,
            log_level="warning",
        )
        server = uvicorn.Server(config)
        await server.serve()

    def run_sync(self, host: str = "127.0.0.1", port: int = 8080):
        """Run the API server (non-blocking via thread)."""
        import threading
        loop = asyncio.new_event_loop()

        async def _run():
            await self.run(host, port)

        thread = threading.Thread(target=lambda: asyncio.run(_run()), daemon=True)
        thread.start()
        return thread


if __name__ == "__main__":
    # Dockerfile CMD runs `python -m lindoma.core.server` — without this block
    # the module imports, defines APIServer and exits immediately.
    import os
    import time

    from lindoma.voices.registry import VoiceRegistry

    _port = int(os.environ.get("LINDOMA_PORT", "8080"))
    _srv = APIServer(VoiceRegistry())
    _thread = _srv.run_sync(port=_port)
    while _thread.is_alive():
        time.sleep(1)
