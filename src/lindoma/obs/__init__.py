"""OBS integration for Lindoma.

Provides:
- OBS Browser Source HTML page (queue/status UI)
- OBS WebSocket client for hotkey/scene control
- /obs/* endpoints on the HTTP API

Status: EXPERIMENTAL / not proven end-to-end. The legacy control transport
is limited to direct loopback connections and has no supported OBS
authentication. Leave authentication enabled in OBS; use audio capture instead
until a supported and tested authenticated control client is integrated. The
test suite exercises mock connections, not a live OBS installation.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import socket
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from functools import partial
from pathlib import Path
from typing import Any, Callable, Optional

from lindoma.voices.registry import VoiceRegistry

logger = logging.getLogger(__name__)


# ─── OBS WebSocket constants ──────────────────────────────────

OBS_DEFAULT_PORT = 4455
OBS_PROTOCOL_VERSION = 5


# ─── Browser Source HTML ──────────────────────────────────────

# Treat chat and API fields as text; loopback does not make their contents trusted.
BROWSER_SOURCE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Lindoma Queue</title>
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body {
    background: transparent;
    font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
    color: #ffffff;
    padding: 12px 16px;
    min-height: 100vh;
  }
  #container {
    max-width: 400px;
    margin: 0 auto;
  }
  .header {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 12px;
    padding-bottom: 8px;
    border-bottom: 1px solid rgba(255,255,255,0.15);
  }
  .header h1 {
    font-size: 18px;
    font-weight: 600;
    color: #0078d4;
  }
  .header .dot {
    width: 10px; height: 10px;
    border-radius: 50%;
    background: #4caf50;
    animation: pulse 2s infinite;
  }
  @keyframes pulse {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.4; }
  }
  .current {
    background: rgba(0, 120, 212, 0.15);
    border: 1px solid rgba(0, 120, 212, 0.3);
    border-radius: 8px;
    padding: 12px;
    margin-bottom: 12px;
  }
  .current .label {
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 1px;
    color: #0078d4;
    margin-bottom: 4px;
  }
  .current .text {
    font-size: 14px;
    font-weight: 500;
    word-break: break-word;
    line-height: 1.4;
  }
  .current .voice {
    font-size: 12px;
    color: rgba(255,255,255,0.6);
    margin-top: 4px;
  }
  .queue {
    margin-top: 8px;
  }
  .queue .label {
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 1px;
    color: rgba(255,255,255,0.5);
    margin-bottom: 6px;
  }
  .queue-item {
    background: rgba(255,255,255,0.06);
    border-radius: 6px;
    padding: 8px 10px;
    margin-bottom: 4px;
    font-size: 13px;
    color: rgba(255,255,255,0.7);
    word-break: break-word;
  }
  .queue-item .voice {
    font-size: 11px;
    color: rgba(0, 120, 212, 0.8);
  }
  .empty {
    color: rgba(255,255,255,0.3);
    font-style: italic;
    font-size: 13px;
    text-align: center;
    padding: 20px 0;
  }
  .status-bar {
    display: flex;
    justify-content: space-between;
    font-size: 11px;
    color: rgba(255,255,255,0.35);
    margin-top: 12px;
    padding-top: 8px;
  }
</style>
</head>
<body>
<div id="container">
  <div class="header">
    <div class="dot" id="status-dot"></div>
    <h1>Lindoma</h1>
  </div>
  <div id="current" class="current" style="display:none;">
    <div class="label">Now Speaking</div>
    <div class="text" id="current-text"></div>
    <div class="voice" id="current-voice"></div>
  </div>
  <div class="queue">
    <div class="label">Queue (<span id="queue-count">0</span>)</div>
    <div id="queue-list"></div>
  </div>
  <div class="status-bar">
    <span id="api-status">Connecting...</span>
    <span id="voice-count">0 voices</span>
  </div>
</div>
<script>
const REFRESH_MS = 3000;
function hiddenText(length) {
  return Number.isInteger(length) && length >= 0
    ? `Text omitted (${length} characters)`
    : 'Text omitted';
}

async function update() {
  try {
    const [qRes, cRes] = await Promise.all([
      fetch('/api/queue'),
      fetch('/api/queue/current')
    ]);
    if (!qRes.ok || !cRes.ok) throw new Error('Queue metadata unavailable');
    const queue = await qRes.json();
    const current = await cRes.json();

    // Current
    const currentEl = document.getElementById('current');
    if (current && current.request_id) {
      currentEl.style.display = 'block';
      document.getElementById('current-text').textContent = hiddenText(current.text_length);
      document.getElementById('current-voice').textContent = current.voice;
    } else {
      currentEl.style.display = 'none';
    }

    // Queue
    document.getElementById('queue-count').textContent = queue.length;
    const listEl = document.getElementById('queue-list');
    listEl.replaceChildren();
    queue.forEach((item, i) => {
      const div = document.createElement('div');
      div.className = 'queue-item';
      const text = document.createElement('div');
      text.textContent = hiddenText(item.text_length);
      const voice = document.createElement('div');
      voice.className = 'voice';
      voice.textContent = `#${i+1}: ${item.voice}`;
      div.append(text, voice);
      listEl.appendChild(div);
    });

    // Status
    document.getElementById('api-status').textContent = 'API connected';
    document.getElementById('status-dot').style.background = '#4caf50';
  } catch (e) {
    document.getElementById('api-status').textContent = 'API offline';
    document.getElementById('status-dot').style.background = '#f44336';
  }

  // Voice count
  try {
    const vRes = await fetch('/api/voices');
    if (!vRes.ok) return;
    const voices = await vRes.json();
    document.getElementById('voice-count').textContent = voices.length + ' voices';
  } catch {}
}

update();
setInterval(update, REFRESH_MS);
</script>
</body>
</html>
"""


# ─── OBS WebSocket Client ─────────────────────────────────────


def _loopback_address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Return a literal loopback address, without resolving any network name."""
    if not isinstance(host, str):
        return None
    value = host.strip()
    if value.lower() == "localhost":
        return ipaddress.IPv4Address("127.0.0.1")
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    if "%" in value:  # no zone/scope in a loopback WebSocket URI
        return None
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    return address if address.is_loopback else None


async def _open_loopback_websocket(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address, port: int
):
    """Use a pre-connected literal socket: no proxy, DNS, or redirect hops."""
    from websockets.asyncio.client import connect

    if not address.is_loopback:
        raise ValueError("OBS transport requires loopback")
    ipv6 = isinstance(address, ipaddress.IPv6Address)
    uri_host = f"[{address}]" if ipv6 else str(address)
    sock = socket.socket(socket.AF_INET6 if ipv6 else socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setblocking(False)
        endpoint = (str(address), port, 0, 0) if ipv6 else (str(address), port)
        await asyncio.wait_for(asyncio.get_running_loop().sock_connect(sock, endpoint), 5.0)
        # With a pre-connected socket the client uses that connection directly
        # and rejects redirects instead of dialing another host.
        return await connect(
            f"ws://{uri_host}:{port}",
            sock=sock,
            open_timeout=5.0,
            close_timeout=2.0,
            ping_interval=20,
            ping_timeout=10,
        )
    except BaseException:
        sock.close()
        raise


@dataclass
class OBSConnection:
    """Experimental legacy control adapter, restricted to local loopback."""

    host: str = "127.0.0.1"
    port: int = OBS_DEFAULT_PORT
    password: str = field(default="", repr=False)
    auto_reconnect: bool = False
    reconnect_delay: float = 5.0

    # Internal state
    _ws: Any = None
    _connected: bool = False
    _closed: bool = False
    _listener_task: Optional[asyncio.Task] = None
    _reconnect_task: Optional[asyncio.Task] = None
    _reconnect_attempts: int = 0
    _current_scene_name: Optional[str] = None
    _scenes_cache: list = field(default_factory=list)
    _subscribed_events: set = field(default_factory=set)
    _event_handlers: dict[str, list[Callable]] = field(default_factory=dict)
    _request_futures: dict[str, asyncio.Future] = field(default_factory=dict)
    _request_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _connect_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def connect(self) -> bool:
        """Open legacy local control only; never send credentials."""
        if self.password:
            logger.warning(
                "Authenticated OBS control is unsupported; keep OBS authentication enabled"
            )
            return False
        address = _loopback_address(self.host)
        if address is None or type(self.port) is not int or not 1 <= self.port <= 65535:
            logger.warning("OBS control requires a loopback address and a valid port")
            return False

        async with self._connect_lock:
            if self._connected:
                return True
            if self._ws is not None:
                await self.disconnect()
            self._closed = False
            try:
                ws = await _open_loopback_websocket(address, self.port)
                if self._closed:
                    await ws.close()
                    return False
                self._ws = ws
                self._listener_task = asyncio.create_task(self._listener(ws))
                # A WebSocket upgrade alone does not establish OBS control.
                if not await self.subscribe_all_events() or self._closed:
                    await self.disconnect()
                    return False
                self._connected = True
                self._reconnect_attempts = 0
                logger.info("OBS legacy connection ready on loopback")
                return True
            except asyncio.CancelledError:
                await self.disconnect()
                raise
            except Exception:
                # Do not log request content, names supplied by remote peers, or secrets.
                logger.warning("Could not establish OBS legacy loopback control")
                await self.disconnect()
                return False

    async def disconnect(self):
        """Close the current connection and cancel pending requests."""
        self._closed = True
        self._connected = False
        listener, self._listener_task = self._listener_task, None
        reconnect, self._reconnect_task = self._reconnect_task, None
        ws, self._ws = self._ws, None
        current = asyncio.current_task()
        tasks = [task for task in (listener, reconnect) if task is not None and task is not current]
        for task in tasks:
            task.cancel()
        try:
            if ws is not None:
                await ws.close()
        except Exception:
            logger.warning("Could not close OBS loopback socket cleanly")
        finally:
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            async with self._request_lock:
                for future in self._request_futures.values():
                    if not future.done():
                        future.cancel("Connection closed")
                self._request_futures.clear()
            self._subscribed_events.clear()

    async def _listener(self, ws):
        """Background listener for incoming legacy messages."""
        try:
            async for msg in ws:
                try:
                    data = json.loads(msg)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
                if not isinstance(data, dict):
                    continue
                msg_type = data.get("request_type") or data.get("op")
                request_id = data.get("request_id", "")
                if isinstance(request_id, str) and request_id:
                    future = self._request_futures.pop(request_id, None)
                    if future is not None and not future.done():
                        if "error" in data or "error_code" in data:
                            future.set_exception(RuntimeError("OBS rejected the legacy request"))
                        else:
                            future.set_result(data.get("data", data))
                    continue
                if isinstance(msg_type, str) and msg_type in self._event_handlers:
                    await self._dispatch_event(msg_type, data)
        except asyncio.CancelledError:
            pass
        except Exception:
            if not self._closed:
                logger.warning("OBS loopback listener stopped")
        finally:
            if self._ws is ws:
                self._connected = False
                self._closed = True
                self._subscribed_events.clear()
                # Wake a request immediately when its transport is gone.
                for future in self._request_futures.values():
                    if not future.done():
                        future.set_exception(ConnectionError("OBS connection closed"))

    async def _dispatch_event(self, event_type: str, data: dict):
        """Dispatch event to all registered handlers."""
        if event_type == OBSEvent.CURRENT_SCENE_CHANGED:
            self._current_scene_name = data.get("sceneName")

        for handler in list(self._event_handlers.get(event_type, [])):
            try:
                if asyncio.iscoroutinefunction(handler):
                    await handler(data)
                else:
                    handler(data)
            except Exception:
                logger.exception("Error in OBS event handler: %s", event_type)

    # ─── Subscription ─────────────────────────────────────────

    async def subscribe_all_events(self) -> bool:
        all_events = [e.value for e in OBSEvent]
        result = await self._send_request(
            "SubscribeToOBSEvents", {"eventSubscriptions": all_events}
        )
        if result is not None:
            self._subscribed_events = set(all_events)
        return result is not None

    def on(self, event: OBSEvent, handler: Callable):
        """Register an event handler.

        Example:
            obs.on(OBSEvent.CURRENT_SCENE_CHANGED, my_handler)
        """
        self._event_handlers.setdefault(event.value, []).append(handler)

    def off(self, event: OBSEvent, handler: Callable):
        """Remove an event handler."""
        handlers = self._event_handlers.get(event.value, [])
        if handler in handlers:
            handlers.remove(handler)

    # ─── Request/response ─────────────────────────────────────

    async def send_request(self, request_type: str, data: dict = None) -> Optional[dict]:
        """Send a request and await the response. Returns None on error."""
        if not self._connected:
            return None
        return await self._send_request(request_type, data)

    async def _send_request(self, request_type: str, data: dict | None = None) -> Optional[dict]:
        ws = self._ws
        if ws is None or self._closed:
            return None

        request_id = str(uuid.uuid4())[:8]
        payload = {
            "obs": str(OBS_PROTOCOL_VERSION),
            "request_type": request_type,
            "request_id": request_id,
            "data": data or {},
        }

        loop = asyncio.get_event_loop()
        future = loop.create_future()

        async with self._request_lock:
            self._request_futures[request_id] = future

        try:
            await ws.send(json.dumps(payload))
            result = await asyncio.wait_for(future, timeout=5.0)
            return result
        except asyncio.TimeoutError:
            logger.warning("OBS request timeout: %s", request_type)
            return None
        except Exception:
            logger.warning("OBS request failed: %s", request_type)
            return None
        finally:
            async with self._request_lock:
                self._request_futures.pop(request_id, None)

    # ─── Scene management ─────────────────────────────────────

    async def get_current_scene(self) -> Optional[str]:
        """Get current program scene name."""
        result = await self.send_request("GetCurrentProgramScene")
        if result:
            self._current_scene_name = result.get("sceneName")
        return self._current_scene_name

    async def get_scenes(self) -> list[dict]:
        """Get all scenes."""
        result = await self.send_request("GetSceneList")
        if result:
            self._scenes_cache = result.get("scenes", [])
        return self._scenes_cache

    async def get_scene_items(self, scene_name: str) -> list[dict]:
        """Get items in a scene."""
        result = await self.send_request("GetSceneItemList", {"sceneName": scene_name})
        return result.get("sceneItems", []) if result else []

    async def switch_scene(self, scene_name: str) -> bool:
        """Switch to a scene. Returns True on success."""
        result = await self.send_request("SetCurrentProgramScene", {"sceneName": scene_name})
        if result:
            self._current_scene_name = scene_name
        return result is not None

    async def get_scene_item_order(self, scene_name: str) -> list[dict]:
        """Get scene items sorted by z-order (top first)."""
        items = await self.get_scene_items(scene_name)
        return sorted(items or [], key=lambda i: i.get("sceneItemId", 0), reverse=True)

    async def get_scene_order(self, scene_name: str) -> list[dict]:
        """Alias for get_scene_item_order."""
        return await self.get_scene_item_order(scene_name)

    async def toggle_scene_item(self, scene_name: str, item_id: int, visible: bool = True) -> bool:
        """Toggle visibility of a scene item."""
        result = await self.send_request(
            "SetSceneItemEnabled",
            {"sceneName": scene_name, "sceneItemId": item_id, "sceneItemEnabled": visible},
        )
        return result is not None

    async def create_scene(self, scene_name: str) -> bool:
        """Create a new scene."""
        result = await self.send_request("CreateScene", {"sceneName": scene_name})
        return result is not None

    # ─── Media source control ─────────────────────────────────

    async def get_media_sources(self) -> list[dict]:
        """Get all media input sources across all scenes."""
        scenes = await self.get_scenes()
        media_sources = []
        for scene in scenes:
            items = await self.get_scene_items(scene.get("name", ""))
            for item in items:
                source = item.get("sceneItemSource", {})
                if source.get("inputKind") == "media_input":
                    media_sources.append(
                        {
                            "scene": scene.get("name"),
                            "source": source.get("sourceName"),
                            "item_id": item.get("sceneItemId"),
                        }
                    )
        return media_sources

    async def media_play(self, source_name: str) -> bool:
        """Start/restart media source."""
        result = await self.send_request("InputActivate", {"inputName": source_name})
        if result:
            await self.send_request("InputMediaPlay", {"inputName": source_name})
        return result is not None

    async def media_pause(self, source_name: str) -> bool:
        """Pause media source."""
        return await self.send_request("InputMediaPause", {"inputName": source_name}) is not None

    async def media_stop(self, source_name: str) -> bool:
        """Stop media source."""
        return await self.send_request("InputMediaStop", {"inputName": source_name}) is not None

    async def media_restart(self, source_name: str) -> bool:
        """Restart media source (stop + play)."""
        result = await self.media_stop(source_name)
        if result:
            result = await self.media_play(source_name)
        return result

    async def set_media_volume(self, source_name: str, volume: float) -> bool:
        """Set media source volume (0.0-1.0, <0.01 means mute)."""
        return (
            await self.send_request(
                "SetInputVolume",
                {"inputName": source_name, "inputMuted": volume < 0.01},
            )
            is not None
        )

    async def set_media_volume_db(self, source_name: str, volume_db: float) -> bool:
        """Set media source volume in dB."""
        return (
            await self.send_request(
                "SetInputVolumeDb",
                {"inputName": source_name, "inputVolumeDb": volume_db},
            )
            is not None
        )

    async def set_media_volume_pct(self, source_name: str, volume_pct: float) -> bool:
        """Set media source volume as percentage."""
        return (
            await self.send_request(
                "SetInputVolumePercent",
                {"inputName": source_name, "inputVolumePercent": volume_pct},
            )
            is not None
        )

    async def toggle_media_mute(self, source_name: str) -> bool:
        """Toggle mute on a media source."""
        result = await self.send_request("GetInputPropertiesList", {"inputName": source_name})
        props = result.get("properties", {}) if result else {}
        is_muted = props.get("mute", False)
        return (
            await self.send_request(
                "SetInputMute",
                {"inputName": source_name, "inputMuted": not is_muted},
            )
            is not None
        )

    # ─── Hotkey triggering ────────────────────────────────────

    async def trigger_hotkey(self, hotkey_name: str) -> bool:
        """Trigger an OBS hotkey by name (OBS 30+ protocol v5)."""
        result = await self.send_request("TriggerHotkeyByName", {"hotkeyName": hotkey_name})
        if result:
            return True

        # Fallback: find by key sequence
        hotkeys = await self.get_all_hotkeys()
        for hk in hotkeys:
            if hk.get("hotkeyName") == hotkey_name:
                seq = hk.get("keySequence", {}).get("keydowns", [])
                if seq:
                    return (
                        await self.send_request(
                            "TriggerHotkeyBySequence",
                            {"keySequence": {"keydowns": seq}},
                        )
                        is not None
                    )
        return False

    async def get_all_hotkeys(self) -> list[dict]:
        """List all OBS hotkeys."""
        result = await self.send_request("GetHotkeyList")
        return result.get("hotkeys", []) if result else []

    # ─── Transition control ───────────────────────────────────

    async def get_transitions(self) -> list[dict]:
        """List available transitions."""
        result = await self.send_request("GetTransitionList")
        return result.get("transitions", []) if result else []

    async def get_current_transition(self) -> Optional[str]:
        """Get current transition type."""
        result = await self.send_request("GetCurrentProgramSceneTransition")
        return result.get("transitionName") if result else None

    async def set_transition(self, transition_name: str) -> bool:
        """Set the current transition type."""
        result = await self.send_request(
            "SetCurrentProgramSceneTransition",
            {"transitionName": transition_name},
        )
        return result is not None

    # ─── Output control ───────────────────────────────────────

    async def start_stream(self) -> bool:
        """Start streaming."""
        return await self.send_request("StartStreaming") is not None

    async def stop_stream(self) -> bool:
        """Stop streaming."""
        return await self.send_request("StopStreaming") is not None

    async def start_record(self) -> bool:
        """Start recording."""
        return await self.send_request("StartRecording") is not None

    async def stop_record(self) -> bool:
        """Stop recording."""
        return await self.send_request("StopRecording") is not None

    async def start_virtualcam(self) -> bool:
        """Start virtual camera."""
        return await self.send_request("StartVirtualCam") is not None

    async def stop_virtualcam(self) -> bool:
        """Stop virtual camera."""
        return await self.send_request("StopVirtualCam") is not None

    async def toggle_stream(self) -> bool:
        """Toggle stream start/stop."""
        result = await self.send_request("GetStreamingStatus")
        streaming = result.get("streaming", False) if result else False
        return await (self.start_stream() if not streaming else self.stop_stream())

    async def toggle_record(self) -> bool:
        """Toggle record start/stop."""
        result = await self.send_request("GetRecordingStatus")
        recording = result.get("recording", False) if result else False
        return await (self.start_record() if not recording else self.stop_record())

    async def toggle_virtualcam(self) -> bool:
        """Toggle virtual camera."""
        result = await self.send_request("GetVirtualCamStatus")
        active = result.get("active", False) if result else False
        return await (self.start_virtualcam() if not active else self.stop_virtualcam())

    async def is_streaming(self) -> bool:
        result = await self.send_request("GetStreamingStatus")
        return result.get("streaming", False) if result else False

    async def is_recording(self) -> bool:
        result = await self.send_request("GetRecordingStatus")
        return result.get("recording", False) if result else False

    # ─── Browser source management ────────────────────────────

    async def create_browser_source(
        self,
        scene_name: str,
        source_name: str,
        url: str,
        width: int = 420,
        height: int = 600,
    ) -> bool:
        """Create a browser source in a scene."""
        items = await self.get_scene_items(scene_name)
        if any(
            item.get("sceneItemSource", {}).get("sourceName") == source_name
            for item in (items or [])
        ):
            return False
        result = await self.send_request(
            "CreateSceneSource",
            {
                "sceneName": scene_name,
                "sourceName": source_name,
                "sourceSettings": {
                    "url": url,
                    "width": width,
                    "height": height,
                    "render": True,
                },
            },
        )
        return result is not None

    async def update_browser_source(
        self,
        scene_name: str,
        source_name: str,
        url: str,
    ) -> bool:
        """Update browser source URL."""
        return (
            await self.send_request(
                "SetSceneSourceSettings",
                {
                    "sceneName": scene_name,
                    "sourceName": source_name,
                    "sourceSettings": {"url": url, "render": True},
                    "_force": True,
                },
            )
            is not None
        )

    # ─── Source visibility ────────────────────────────────────

    async def get_source_visible(self, scene_name: str, source_name: str) -> Optional[bool]:
        """Check if a source is visible in a scene."""
        items = await self.get_scene_items(scene_name)
        for item in items or []:
            if item.get("sceneItemSource", {}).get("sourceName") == source_name:
                return item.get("sceneItemEnabled", True)
        return None

    async def set_source_visible(self, scene_name: str, source_name: str, visible: bool) -> bool:
        """Set visibility of a source in a scene."""
        items = await self.get_scene_items(scene_name)
        for item in items or []:
            if item.get("sceneItemSource", {}).get("sourceName") == source_name:
                return await self.toggle_scene_item(scene_name, item["sceneItemId"], visible)
        return False

    # ─── Connection state ─────────────────────────────────────

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def current_scene(self) -> Optional[str]:
        return self._current_scene_name

    @property
    def scenes_cache(self) -> list[dict]:
        return self._scenes_cache

    async def get_status(self) -> dict:
        """Get comprehensive OBS status."""
        result = {
            "connected": self._connected,
            "current_scene": self._current_scene_name,
            "scenes": [],
            "streaming": False,
            "recording": False,
            "virtualcam": False,
        }
        if not self._connected:
            return result

        scenes = await self.get_scenes()
        result["scenes"] = [s.get("name") for s in scenes]

        stream = await self.send_request("GetStreamingStatus")
        result["streaming"] = stream.get("streaming", False) if stream else False

        record = await self.send_request("GetRecordingStatus")
        result["recording"] = record.get("recording", False) if record else False

        vc = await self.send_request("GetVirtualCamStatus")
        result["virtualcam"] = vc.get("active", False) if vc else False

        return result


# ─── OBS Event types ──────────────────────────────────────────


class OBSEvent(str, Enum):
    """OBS WebSocket event types."""

    CURRENT_SCENE_CHANGED = "CurrentProgramSceneChanged"
    SCENE_LIST_CHANGED = "SceneListChanged"
    SCENE_ITEM_ACTIVE = "SceneItemActiveChanged"
    MEDIA_START = "MediaStart"
    MEDIA_STOP = "MediaStop"
    MEDIA_RESTART = "MediaRestart"
    TRANSITION_START = "TransitionStart"
    TRANSITION_STOP = "TransitionStop"
    STREAM_START = "StreamStart"
    STREAM_STOP = "StreamStop"
    RECORDING_START = "RecordingStart"
    RECORDING_STOP = "RecordingStop"
    OUTPUT_START = "OutputStart"
    OUTPUT_STOP = "OutputStop"
    VIRTUALCAM_START = "VirtualCamStart"
    VIRTUALCAM_STOP = "VirtualCamStop"
    INPUT_VOLUME = "InputVolumeChanged"
    SOURCE_ACTIVATED = "SourceActivated"
    SOURCE_DEACTIVATED = "SourceDeactivated"
    FILTER_ADDED = "FilterAdded"
    FILTER_REMOVED = "FilterRemoved"
    TRANSITION_END = "TransitionEnded"


class TriggerAction(str, Enum):
    """Actions a trigger can fire."""

    SPEAK = "speak"
    SPEAK_TEXT = "speak_text"
    SWITCH_SCENE = "switch_scene"
    TOGGLE_MEDIA = "toggle_media"
    CLEAR_QUEUE = "clear_queue"
    PAUSE_QUEUE = "pause_queue"
    RESUME_QUEUE = "resume_queue"
    FLASH_SCENE = "flash_scene"


@dataclass
class OBSAction:
    """A trigger action with parameters."""

    action: TriggerAction
    params: dict = field(default_factory=dict)

    def validate(self) -> tuple[bool, str]:
        if self.action == TriggerAction.SPEAK_TEXT:
            if not self.params.get("text"):
                return False, "speak_text requires 'text'"
            if not self.params.get("voice"):
                return False, "speak_text requires 'voice'"
        if self.action == TriggerAction.SWITCH_SCENE and not self.params.get("scene"):
            return False, "switch_scene requires 'scene'"
        if self.action == TriggerAction.TOGGLE_MEDIA and not self.params.get("media_name"):
            return False, "toggle_media requires 'media_name'"
        if self.action == TriggerAction.FLASH_SCENE:
            if not self.params.get("scene"):
                return False, "flash_scene requires 'scene'"
            if not self.params.get("revert_scene"):
                return False, "flash_scene requires 'revert_scene'"
        return True, ""


@dataclass
class OBSTrigger:
    """A trigger that fires on OBS events."""

    id: str
    name: str
    event: OBSEvent
    actions: list[OBSAction]
    enabled: bool = True
    cooldown: float = 0.0
    condition: Optional[str] = None  # scene_name must match

    def validate(self) -> tuple[bool, str]:
        if not self.actions:
            return False, "trigger must have at least one action"
        for action in self.actions:
            ok, err = action.validate()
            if not ok:
                return False, f"action failed: {err}"
        return True, ""


# ─── Trigger Engine ────────────────────────────────────────────


class OBSTriggerEngine:
    """Event-driven trigger engine for OBS events → Lindoma actions."""

    def __init__(self, obs: OBSConnection, settings: dict = None):
        self.obs = obs
        self.settings = settings or {}
        self.triggers: dict[str, OBSTrigger] = {}
        self._trigger_callbacks: dict[str, Callable] = {}
        self._last_fired: dict[str, float] = {}
        self._enabled = True
        self._action_handlers: dict[TriggerAction, Callable] = {}

    def register_handler(self, action: TriggerAction, handler: Callable):
        """Register a handler for a trigger action."""
        self._action_handlers[action] = handler

    def add_trigger(self, trigger: OBSTrigger) -> bool:
        ok, err = trigger.validate()
        if not ok:
            logger.warning("Invalid trigger '%s': %s", trigger.name, err)
            return False
        if trigger.id in self.triggers:
            return False
        callback = partial(self._on_event, trigger)
        self.obs.on(trigger.event, callback)
        self.triggers[trigger.id] = trigger
        self._trigger_callbacks[trigger.id] = callback
        return True

    def remove_trigger(self, trigger_id: str) -> bool:
        trigger = self.triggers.pop(trigger_id, None)
        callback = self._trigger_callbacks.pop(trigger_id, None)
        self._last_fired.pop(trigger_id, None)
        if trigger is not None and callback is not None:
            self.obs.off(trigger.event, callback)
        return trigger is not None

    def get_trigger(self, trigger_id: str) -> Optional[OBSTrigger]:
        return self.triggers.get(trigger_id)

    def list_triggers(self) -> list[dict]:
        return [
            {
                "id": t.id,
                "name": t.name,
                "event": t.event.value,
                "actions": [{"action": a.action.value, "params": a.params} for a in t.actions],
                "enabled": t.enabled,
                "cooldown": t.cooldown,
                "condition": t.condition,
            }
            for t in self.triggers.values()
        ]

    async def _on_event(self, trigger: OBSTrigger, data: dict):
        if not self._enabled or not trigger.enabled or self.triggers.get(trigger.id) is not trigger:
            return

        now = time.time()
        last = self._last_fired.get(trigger.id, 0)
        if trigger.cooldown > 0 and (now - last) < trigger.cooldown:
            return

        if trigger.condition:
            current = await self.obs.get_current_scene()
            if current != trigger.condition:
                return

        logger.info("Trigger '%s' fired on %s", trigger.name, trigger.event.value)
        for action in trigger.actions:
            if self.triggers.get(trigger.id) is not trigger:
                return
            await self._execute_action(trigger, action)

        if self.triggers.get(trigger.id) is trigger:
            self._last_fired[trigger.id] = time.time()

    async def _execute_action(self, trigger: OBSTrigger, action: OBSAction):
        params = action.params

        handler = self._action_handlers.get(action.action)
        if handler:
            await handler(trigger, action)
            return

        if action.action == TriggerAction.SPEAK:
            text = params.get("text", "")
            voice = params.get("voice", "")
            if isinstance(text, str) and text and voice:
                logger.info("OBS trigger speak requested (%d characters)", len(text))
        elif action.action == TriggerAction.SPEAK_TEXT:
            text = params.get("text", "")
            voice = params.get("voice", "")
            if not isinstance(text, str):
                return
            if "{scene_name}" in text:
                scene = await self.obs.get_current_scene() or "unknown"
                text = text.replace("{scene_name}", scene)
            if text and voice:
                logger.info("OBS trigger speak_text requested (%d characters)", len(text))
        elif action.action == TriggerAction.SWITCH_SCENE:
            scene = params.get("scene")
            if scene:
                result = await self.obs.switch_scene(scene)
                logger.info(
                    "[trigger:%s] switch_scene: %s→%s %s",
                    trigger.name,
                    self.obs.current_scene,
                    scene,
                    "OK" if result else "FAIL",
                )
        elif action.action == TriggerAction.TOGGLE_MEDIA:
            media = params.get("media_name", "")
            if media:
                await self.obs.toggle_media_mute(media)
                logger.info("[trigger:%s] toggle_mute: %s", trigger.name, media)
        elif action.action == TriggerAction.CLEAR_QUEUE:
            logger.info("[trigger:%s] clear_queue", trigger.name)
        elif action.action == TriggerAction.PAUSE_QUEUE:
            logger.info("[trigger:%s] pause_queue", trigger.name)
        elif action.action == TriggerAction.RESUME_QUEUE:
            logger.info("[trigger:%s] resume_queue", trigger.name)
        elif action.action == TriggerAction.FLASH_SCENE:
            target = params.get("scene", "")
            revert = params.get("revert_scene", "")
            if target and revert:
                await self.obs.switch_scene(target)
                logger.info("[trigger:%s] flash: %s→%s→%s", trigger.name, revert, target, revert)
                await asyncio.sleep(params.get("flash_duration", 2.0))
                await self.obs.switch_scene(revert)

    def enable_all(self):
        self._enabled = True

    def disable_all(self):
        self._enabled = False


# ─── Default triggers ──────────────────────────────────────────


def create_default_triggers(obs: OBSConnection, settings: dict = None) -> OBSTriggerEngine:
    """Create sensible default triggers."""
    engine = OBSTriggerEngine(obs, settings)

    engine.add_trigger(
        OBSTrigger(
            id="stream_start_greeting",
            name="Stream Start Greeting",
            event=OBSEvent.STREAM_START,
            actions=[
                OBSAction(
                    TriggerAction.SPEAK_TEXT,
                    {
                        "text": "Привет всем! Стрим начался!",
                        "voice": "ru-RU-DmitryNeural",
                        "volume": 1.0,
                    },
                )
            ],
            cooldown=30.0,
        )
    )

    engine.add_trigger(
        OBSTrigger(
            id="stream_stop_farewell",
            name="Stream Stop Farewell",
            event=OBSEvent.STREAM_STOP,
            actions=[
                OBSAction(
                    TriggerAction.SPEAK_TEXT,
                    {
                        "text": "Стрим завершён. Спасибо за просмотр!",
                        "voice": "ru-RU-DmitryNeural",
                        "volume": 1.0,
                    },
                )
            ],
            cooldown=60.0,
        )
    )

    engine.add_trigger(
        OBSTrigger(
            id="scene_change_announce",
            name="Scene Change Announcement",
            event=OBSEvent.CURRENT_SCENE_CHANGED,
            actions=[
                OBSAction(
                    TriggerAction.SPEAK_TEXT,
                    {
                        "text": "Сцена изменена на: {scene_name}",
                        "voice": "ru-RU-DmitryNeural",
                        "volume": 0.7,
                    },
                )
            ],
        )
    )

    engine.add_trigger(
        OBSTrigger(
            id="recording_start_notify",
            name="Recording Start Notification",
            event=OBSEvent.RECORDING_START,
            actions=[
                OBSAction(
                    TriggerAction.SPEAK_TEXT,
                    {
                        "text": "Запись началась",
                        "voice": "ru-RU-DmitryNeural",
                        "volume": 0.5,
                    },
                )
            ],
        )
    )

    return engine
