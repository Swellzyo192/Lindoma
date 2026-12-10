"""Lindoma Stream Deck integration.

Connects to a physical Elgato Stream Deck via the local WebSocket server
(port 5250 on Windows). Supports key images, key press events, and sync
with OBS scenes + TTS queue.

Protocol: Elgato Stream Deck SDK v2.2
  - Device discovery: UDP multicast (port 5250) or local WS server
  - WebSocket: ws://127.0.0.1:5250 (auto-discovered)
  - Messages: JSON with "event", "context", "payload"

Status: EXPERIMENTAL / not proven on hardware. The manager and action handler
are real, but the test suite only constructs them without a physical deck — no
live Stream Deck run has proven them yet.
"""

from __future__ import annotations

import json
import asyncio
import logging
import time
from enum import Enum, auto
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Callable, Awaitable

import aiohttp

logger = logging.getLogger(__name__)

# ─── Stream Deck constants ─────────────────────────────────────

STREAM_DECK_TCP_PORT = 5250
STREAM_DECK_PROTOCOL_VERSION = 5

# Key grid: 5 columns × 3 rows for standard Stream Deck (XL has 5×4)
DEFAULT_ROWS = 3
DEFAULT_COLS = 5
TOTAL_KEYS = DEFAULT_ROWS * DEFAULT_COLS  # 15

# ─── Key image dimensions ──────────────────────────────────────

KEY_IMAGE_WIDTH = 280
KEY_IMAGE_HEIGHT = 280


# ─── Preset key layouts ────────────────────────────────────────

class DeckLayout(Enum):
    """Predefined key mappings for common use cases."""
    OBS_CONTROL = "obs_control"
    TTS_QUEUE = "tts_queue"
    MIXED = "mixed"


# Key layout definition: (row, col) -> {label, action, image_type}
LAYOUTS: dict[DeckLayout, list[dict]] = {
    DeckLayout.OBS_CONTROL: [
        # Row 0: scenes
        {"key": 0, "label": "Scene 1", "action": "switch_scene", "param": 1},
        {"key": 1, "label": "Scene 2", "action": "switch_scene", "param": 2},
        {"key": 2, "label": "Scene 3", "action": "switch_scene", "param": 3},
        {"key": 3, "label": "Scene 4", "action": "switch_scene", "param": 4},
        {"key": 4, "label": "Scene 5", "action": "switch_scene", "param": 5},
        # Row 1: stream/recording actions
        {"key": 5, "label": "▶ Stream", "action": "toggle_stream"},
        {"key": 6, "label": "● Rec", "action": "toggle_recording"},
        {"key": 7, "label": "🎤 Live", "action": "toggle_virtual_cam"},
        {"key": 8, "label": "Mute Mic", "action": "mute_mic"},
        {"key": 9, "label": "🔇 Mute", "action": "toggle_mute"},
        # Row 2: media & extras
        {"key": 10, "label": "▶ Media", "action": "play_media", "param": "media1"},
        {"key": 11, "label": "⏸ Media", "action": "pause_media", "param": "media1"},
        {"key": 12, "label": "⏹ Media", "action": "stop_media", "param": "media1"},
        {"key": 13, "label": "📋 Queue", "action": "open_queue_panel"},
        {"key": 14, "label": "🔄 Reset", "action": "reload_config"},
    ],
    DeckLayout.TTS_QUEUE: [
        {"key": 0, "label": "🎙 Speak", "action": "speak_selected"},
        {"key": 1, "label": "🔤 Text", "action": "speak_prompt"},
        {"key": 2, "label": "▶ Play", "action": "queue_play"},
        {"key": 3, "label": "⏸ Pause", "action": "queue_pause"},
        {"key": 4, "label": "⏹ Stop", "action": "queue_stop"},
        {"key": 5, "label": "🗑 Clear", "action": "queue_clear"},
        {"key": 6, "label": "↑ Volume", "action": "volume_up"},
        {"key": 7, "label": "↓ Volume", "action": "volume_down"},
        {"key": 8, "label": "⬆ Speed", "action": "speed_up"},
        {"key": 9, "label": "⬇ Speed", "action": "speed_down"},
        {"key": 10, "label": "🎧 Voice 1", "action": "select_voice", "param": "voice1"},
        {"key": 11, "label": "🎧 Voice 2", "action": "select_voice", "param": "voice2"},
        {"key": 12, "label": "🎧 Voice 3", "action": "select_voice", "param": "voice3"},
        {"key": 13, "label": "🎧 Voice 4", "action": "select_voice", "param": "voice4"},
        {"key": 14, "label": "⚙ Settings", "action": "open_settings"},
    ],
    DeckLayout.MIXED: [
        # Row 0: quick scenes
        {"key": 0, "label": "🎬 Scene", "action": "switch_scene", "param": "default"},
        {"key": 1, "label": "▶ Stream", "action": "toggle_stream"},
        {"key": 2, "label": "● Rec", "action": "toggle_recording"},
        {"key": 3, "label": "🎤 Live", "action": "toggle_virtual_cam"},
        {"key": 4, "label": "🔇 Mute", "action": "toggle_mute"},
        # Row 1: TTS queue
        {"key": 5, "label": "🎙 Speak", "action": "speak_selected"},
        {"key": 6, "label": "🔤 Text", "action": "speak_prompt"},
        {"key": 7, "label": "▶ Play", "action": "queue_play"},
        {"key": 8, "label": "⏸ Pause", "action": "queue_pause"},
        {"key": 9, "label": "⏹ Stop", "action": "queue_stop"},
        # Row 2: controls
        {"key": 10, "label": "🗑 Clear", "action": "queue_clear"},
        {"key": 11, "label": "↑ Vol", "action": "volume_up"},
        {"key": 12, "label": "↓ Vol", "action": "volume_down"},
        {"key": 13, "label": "🔄 Reset", "action": "reload_config"},
        {"key": 14, "label": "⚙ Set", "action": "open_settings"},
    ],
}


# ─── Action enum ───────────────────────────────────────────────

class DeckAction(Enum):
    """Stream Deck button actions mapped to Lindoma operations."""
    # OBS actions
    SWITCH_SCENE = "switch_scene"
    TOGGLE_STREAM = "toggle_stream"
    TOGGLE_RECORDING = "toggle_recording"
    TOGGLE_VIRTUAL_CAM = "toggle_virtual_cam"
    MUTE_MIC = "mute_mic"
    TOGGLE_MUTE = "toggle_mute"
    PLAY_MEDIA = "play_media"
    PAUSE_MEDIA = "pause_media"
    STOP_MEDIA = "stop_media"

    # TTS/Queue actions
    SPEAK_SELECTED = "speak_selected"
    SPEAK_PROMPT = "speak_prompt"
    QUEUE_PLAY = "queue_play"
    QUEUE_PAUSE = "queue_pause"
    QUEUE_STOP = "queue_stop"
    QUEUE_CLEAR = "queue_clear"
    VOLUME_UP = "volume_up"
    VOLUME_DOWN = "volume_down"
    SPEED_UP = "speed_up"
    SPEED_DOWN = "speed_down"
    SELECT_VOICE = "select_voice"

    # UI actions
    OPEN_QUEUE_PANEL = "open_queue_panel"
    OPEN_SETTINGS = "open_settings"
    RELOAD_CONFIG = "reload_config"


# ─── Key state & callbacks ─────────────────────────────────────

@dataclass
class DeckKeyState:
    """Runtime state for a single key."""
    key_index: int
    label: str = ""
    image_path: Optional[str] = None
    is_touched: bool = False
    color: str = "white"  # "white" or "black" keycap
    action: Optional[DeckAction] = None
    param: Optional[str] = None
    on_press: Optional[Callable[["DeckKeyState"], Awaitable[None]]] = None
    on_release: Optional[Callable[["DeckKeyState"], Awaitable[None]]] = None


@dataclass
class DeckConnectionState:
    """Stream Deck device state."""
    device_type: str = ""  # "Stream Deck", "Stream Deck XL", "Stream Deck Mini"
    serial: str = ""
    rows: int = DEFAULT_ROWS
    cols: int = DEFAULT_COLS
    total_keys: int = TOTAL_KEYS
    connected: bool = False
    firmware_version: str = ""


# ─── Deck manager ──────────────────────────────────────────────

class StreamDeckManager:
    """Manage a physical Stream Deck device.

    Connects to the Stream Deck via its local WebSocket server and
    exposes key press callbacks, image updates, and state sync with
    OBS and the TTS queue.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = STREAM_DECK_TCP_PORT,
        layout: DeckLayout = DeckLayout.MIXED,
        key_color: str = "white",
    ):
        self.host = host
        self.port = port
        self._ws_url = f"ws://{host}:{port}"
        self._key_color = key_color
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._session: Optional[aiohttp.ClientSession] = None
        self._connected = False
        self._device_state = DeckConnectionState()
        self._key_states: list[DeckKeyState] = []
        self._layout = layout
        self._context: Optional[str] = None  # Per-device context token
        self._running = False
        self._listener_task: Optional[asyncio.Task] = None
        self._lock = asyncio.Lock()

    # ─── Lifecycle ────────────────────────────────────────────

    async def connect(self) -> bool:
        """Connect to the Stream Deck device.

        Returns True on success, False on failure.
        """
        if self._connected:
            logger.debug("Stream Deck already connected")
            return True

        try:
            self._session = aiohttp.ClientSession()
            self._ws = await self._session.ws_connect(self._ws_url, timeout=aiohttp.ClientTimeout(total=10))

            # Send init message
            init = {
                "event": "com.elgato.streamDeck.bringsToForeground",
                "payload": {"application": {"name": "Lindoma", "platform": "windows"}},
            }
            await self._send(init)

            # Subscribe to key events
            subscribe = {
                "event": "com.elgato.streamDeck.receiveKey",
                "target": {"uuid": ""},  # empty = all devices
            }
            await self._send(subscribe)

            self._connected = True
            self._running = True
            self._listener_task = asyncio.create_task(self._listener_loop())
            logger.info("Stream Deck connected")
            return True

        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
            logger.warning("Stream Deck connect failed: %s", e)
            self._connected = False
            if self._session:
                await self._session.close()
                self._session = None
            return False

    async def disconnect(self) -> None:
        """Disconnect from the Stream Deck."""
        self._running = False
        if self._listener_task:
            self._listener_task.cancel()
            try:
                await self._listener_task
            except asyncio.CancelledError:
                pass
            self._listener_task = None

        if self._ws:
            await self._ws.close()
            self._ws = None

        if self._session:
            await self._session.close()
            self._session = None

        self._connected = False
        self._context = None
        logger.info("Stream Deck disconnected")

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def device_state(self) -> DeckConnectionState:
        return self._device_state

    @property
    def key_states(self) -> list[DeckKeyState]:
        return self._key_states

    # ─── Layout & key setup ───────────────────────────────────

    def apply_layout(self, layout: DeckLayout) -> None:
        """Apply a preset key layout."""
        self._layout = layout
        self._key_states = []
        for item in LAYOUTS[layout]:
            key = DeckKeyState(
                key_index=item["key"],
                label=item["label"],
                action=DeckAction[item["action"].upper()] if item["action"].upper() in DeckAction.__members__ else None,
                param=item.get("param"),
                color=self._key_color,
            )
            self._key_states.append(key)

        # Fill remaining keys with empty state
        while len(self._key_states) < TOTAL_KEYS:
            self._key_states.append(DeckKeyState(key_index=len(self._key_states)))

    def set_key_image(self, key_index: int, image_path: str) -> bool:
        """Set a key's display image and send it to the device."""
        if key_index < 0 or key_index >= TOTAL_KEYS:
            return False
        if not self._connected or not self._context:
            return False

        self._key_states[key_index].image_path = image_path
        asyncio.ensure_future(self._send_key_image(key_index, image_path))
        return True

    def set_key_label(self, key_index: int, label: str) -> None:
        """Update a key's label (for dynamic status)."""
        if 0 <= key_index < TOTAL_KEYS:
            self._key_states[key_index].label = label

    def set_key_callback(
        self,
        key_index: int,
        on_press: Optional[Callable[["DeckKeyState"], Awaitable[None]]] = None,
        on_release: Optional[Callable[["DeckKeyState"], Awaitable[None]]] = None,
    ) -> None:
        """Register callbacks for a specific key."""
        if 0 <= key_index < TOTAL_KEYS:
            state = self._key_states[key_index]
            state.on_press = on_press
            state.on_release = on_release

    def clear_key(self, key_index: int) -> None:
        """Reset a key to its default state."""
        if 0 <= key_index < TOTAL_KEYS:
            self._key_states[key_index] = DeckKeyState(key_index=key_index, color=self._key_color)

    def flash_key(self, key_index: int, times: int = 2, interval_ms: int = 200) -> bool:
        """Flash a key white (feedback)."""
        if not self._connected or not self._context:
            return False

        async def _flash():
            for i in range(times):
                await self._send({
                    "event": "com.elgato.streamDeck.keyUp",
                    "target": {"uuid": self._context, "index": key_index},
                    "payload": {"color": self._key_color},
                })
                await asyncio.sleep(interval_ms / 1000)
                await self._send({
                    "event": "com.elgato.streamDeck.keyDown",
                    "target": {"uuid": self._context, "index": key_index},
                    "payload": {"color": "black"},
                })
                await asyncio.sleep(interval_ms / 1000)

        asyncio.ensure_future(_flash())
        return True

    # ─── Status sync ──────────────────────────────────────────

    def update_scene_label(self, current_scene: str) -> None:
        """Update scene key labels to show the active scene."""
        for key in self._key_states:
            if key.action == DeckAction.SWITCH_SCENE:
                if key.label == f"Scene {key.param}":
                    if str(key.param) == current_scene:
                        key.label = f"▶ {key.param}"
                    else:
                        key.label = f"  {key.param}"

    def update_queue_status(self, queue_size: int, is_playing: bool) -> None:
        """Update queue-related key labels."""
        play_key = next((k for k in self._key_states if k.action == DeckAction.QUEUE_PLAY), None)
        if play_key:
            play_key.label = f"▶ {'Playing' if is_playing else 'Paused'}"

    # ─── Internal ─────────────────────────────────────────────

    async def _send(self, message: dict) -> None:
        """Send a JSON message to the Stream Deck WebSocket."""
        if self._ws and not self._ws.closed:
            await self._ws.send_json(message)

    async def _listener_loop(self) -> None:
        """Listen for messages from the Stream Deck."""
        try:
            async with self._ws:
                async for msg in self._ws:
                    if not self._running:
                        break

                    if msg.type == aiohttp.WSMsgType.TEXT:
                        data = json.loads(msg.data)
                        await self._handle_message(data)
                    elif msg.type == aiohttp.WSMsgType.ERROR:
                        logger.error("Stream Deck connection error")
                        break
                    elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSE):
                        break

        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error("Stream Deck listener error: %s", e)

    async def _handle_message(self, data: dict) -> None:
        """Dispatch incoming Stream Deck messages."""
        event = data.get("event", "")

        if event == "com.elgato.streamDeck.didAppear":
            # Device connected
            payload = data.get("payload", {})
            self._device_state = DeckConnectionState(
                device_type=payload.get("deviceTypeString", "Stream Deck"),
                serial=payload.get("serialNumber", ""),
                connected=True,
            )
            self._context = data.get("context", "")
            logger.info("Stream Deck appeared: %s (serial: %s)", self._device_state.device_type, self._device_state.serial)
            return

        if event == "com.elgato.streamDeck.keyDown":
            payload = data.get("payload", {})
            key_index = payload.get("eventInfo", {}).get("colMajorIndex", -1)
            if 0 <= key_index < TOTAL_KEYS:
                key = self._key_states[key_index]
                logger.debug("Key %d pressed: %s", key_index, key.label)
                if key.on_press:
                    try:
                        await key.on_press(key)
                    except Exception as e:
                        logger.error("Key press callback error: %s", e)

        elif event == "com.elgato.streamDeck.keyUp":
            payload = data.get("payload", {})
            key_index = payload.get("eventInfo", {}).get("colMajorIndex", -1)
            if 0 <= key_index < TOTAL_KEYS:
                key = self._key_states[key_index]
                if key.on_release:
                    try:
                        await key.on_release(key)
                    except Exception as e:
                        logger.error("Key release callback error: %s", e)

    async def _send_key_image(self, key_index: int, image_path: str) -> None:
        """Send an image to a specific key."""
        if not self._connected or not self._context:
            return
        try:
            loop = asyncio.get_event_loop()
            with open(image_path, "rb") as f:
                image_bytes = await loop.run_in_executor(None, f.read)

            import base64
            encoded = base64.b64encode(image_bytes).decode("ascii")

            await self._send({
                "event": "com.elgato.streamDeck.setImage",
                "target": {"uuid": self._context, "index": key_index},
                "payload": {"image": encoded, "width": KEY_IMAGE_WIDTH, "height": KEY_IMAGE_HEIGHT},
            })
        except Exception as e:
            logger.error("Failed to set key image for key %d: %s", key_index, e)


# ─── Re-exports for convenience ────────────────────────────────

from lindoma.streamdeck.actions import StreamDeckActionHandler  # noqa: F401
