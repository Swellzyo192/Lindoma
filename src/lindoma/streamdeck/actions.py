"""Stream Deck action handler — bridges key presses to Lindoma operations."""

from __future__ import annotations

import json
import re
import logging
from typing import Protocol, TYPE_CHECKING

if TYPE_CHECKING:
    from lindoma.streamdeck import StreamDeckManager, DeckKeyState
    from lindoma.tts._base_types import BaseEngine
    from lindoma.voices.registry import VoiceRegistry

logger = logging.getLogger(__name__)


_BODY_LIMIT = 24 * 1024


def _local_origin(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"http://(127\.0\.0\.1|\[::1\])(?::([1-9][0-9]{0,4}))?/?", value)
    if not match:
        return None
    host, port = match.groups()
    if port and int(port) > 65535:
        return None
    return "http://" + host + (":" + port if port else "")


class _DeckOBS(Protocol):
    """Legacy optional adapter expected by direct deck callbacks."""

    async def set_current_program_scene(self, scene_name: str) -> object: ...
    async def get_is_streaming(self) -> bool: ...
    async def stop_stream(self) -> object: ...
    async def start_stream(self) -> object: ...
    async def get_is_recording(self) -> bool: ...
    async def stop_recording(self) -> object: ...
    async def start_recording(self) -> object: ...
    async def get_is_virtcam_active(self) -> bool: ...
    async def stop_virtual_cam(self) -> object: ...
    async def start_virtual_cam(self) -> object: ...


class StreamDeckActionHandler:
    """Route Stream Deck key presses to Lindoma backend operations.

    Connects the Stream Deck manager to:
    - OBS connection (Phase 3): scene switching, stream/recording toggle, media
    - TTS engine: speak, queue control, volume/speed
    - App: queue panel, settings, config reload
    """

    def __init__(
        self,
        deck: StreamDeckManager,
        obs_connection: _DeckOBS | None = None,
        tts_engine: BaseEngine | None = None,
        voice_registry: VoiceRegistry | None = None,
        api_base_url: str = "http://127.0.0.1:8080",
    ) -> None:
        self.deck = deck
        self.obs = obs_connection
        self.tts = tts_engine
        self.registry = voice_registry
        self.api_base = _local_origin(api_base_url)

        # Register all key callbacks
        self._register_all()

    def _register_all(self) -> None:
        """Map every DeckAction to its handler."""
        mapping = {
            # OBS actions
            "switch_scene": self._handle_switch_scene,
            "toggle_stream": self._handle_toggle_stream,
            "toggle_recording": self._handle_toggle_recording,
            "toggle_virtual_cam": self._handle_toggle_virtual_cam,
            "mute_mic": self._handle_mute_mic,
            "toggle_mute": self._handle_toggle_mute,
            "play_media": lambda k: self._handle_media(k, "play"),
            "pause_media": lambda k: self._handle_media(k, "pause"),
            "stop_media": lambda k: self._handle_media(k, "stop"),

            # TTS actions
            "speak_selected": self._handle_speak_selected,
            "speak_prompt": self._handle_speak_prompt,
            "queue_play": self._handle_queue_play,
            "queue_pause": self._handle_queue_pause,
            "queue_stop": self._handle_queue_stop,
            "queue_clear": self._handle_queue_clear,
            "volume_up": self._handle_volume_up,
            "volume_down": self._handle_volume_down,
            "speed_up": self._handle_speed_up,
            "speed_down": self._handle_speed_down,
            "select_voice": lambda k: self._handle_select_voice(k),

            # UI actions
            "open_queue_panel": self._handle_open_queue_panel,
            "open_settings": self._handle_open_settings,
            "reload_config": self._handle_reload_config,
        }

        for key_state in self.deck.key_states:
            if key_state.action:
                handler = mapping.get(key_state.action.value)
                if handler:
                    self.deck.set_key_callback(
                        key_state.key_index,
                        on_press=handler,
                    )

    # ─── OBS handlers ───────────────────────────────────────

    async def _handle_switch_scene(self, key: DeckKeyState) -> None:
        """Switch OBS scene."""
        if not key.param:
            return
        logger.info("Stream Deck: switch to scene")
        self.deck.flash_key(key.key_index)

        if self.obs:
            # Use the OBS WebSocket client directly
            try:
                await self.obs.set_current_program_scene(key.param)
            except Exception:
                logger.error("OBS scene switch failed")

        # Fallback: HTTP API
        await self._api_post("/obs/scene/program", {"scene_name": key.param})

    async def _handle_toggle_stream(self, key: DeckKeyState) -> None:
        """Toggle OBS streaming."""
        self.deck.flash_key(key.key_index)
        if self.obs:
            try:
                is_streaming = await self.obs.get_is_streaming()
                if is_streaming:
                    await self.obs.stop_stream()
                else:
                    await self.obs.start_stream()
            except Exception:
                logger.error("OBS stream toggle failed")
        await self._api_post("/obs/stream-toggle")

    async def _handle_toggle_recording(self, key: DeckKeyState) -> None:
        """Toggle OBS recording."""
        self.deck.flash_key(key.key_index)
        if self.obs:
            try:
                is_recording = await self.obs.get_is_recording()
                if is_recording:
                    await self.obs.stop_recording()
                else:
                    await self.obs.start_recording()
            except Exception:
                logger.error("OBS recording toggle failed")
        await self._api_post("/obs/recording-toggle")

    async def _handle_toggle_virtual_cam(self, key: DeckKeyState) -> None:
        """Toggle OBS virtual camera."""
        self.deck.flash_key(key.key_index)
        if self.obs:
            try:
                is_active = await self.obs.get_is_virtcam_active()
                if is_active:
                    await self.obs.stop_virtual_cam()
                else:
                    await self.obs.start_virtual_cam()
            except Exception:
                logger.error("OBS virtual cam toggle failed")
        await self._api_post("/obs/virtcam-toggle")

    async def _handle_mute_mic(self, key: DeckKeyState) -> None:
        """Toggle microphone mute."""
        self.deck.flash_key(key.key_index)
        await self._api_post("/obs/mute-toggle")

    async def _handle_toggle_mute(self, key: DeckKeyState) -> None:
        """Toggle all audio mute."""
        self.deck.flash_key(key.key_index)
        await self._api_post("/obs/audio-toggle")

    async def _handle_media(self, key: DeckKeyState, action: str) -> None:
        """Play/pause/stop media input."""
        if not key.param:
            return
        self.deck.flash_key(key.key_index)
        method = action if action == "play" else f"media_{action}"
        await self._api_post(f"/obs/media/{method}", {"input": key.param})

    # ─── TTS handlers ───────────────────────────────────────

    async def _handle_speak_selected(self, key: DeckKeyState) -> None:
        """Speak selected text from queue."""
        self.deck.flash_key(key.key_index)
        await self._api_post("/tts/speak")

    async def _handle_speak_prompt(self, key: DeckKeyState) -> None:
        """Open speak prompt (return data for UI)."""
        self.deck.flash_key(key.key_index)
        result = await self._api_json("/obs/key-event", {"action": "speak_prompt"})
        if result and result.get("text"):
            await self._api_json("/tts/speak", {"text": result["text"]})

    async def _handle_queue_play(self, key: DeckKeyState) -> None:
        """Resume TTS queue."""
        self.deck.flash_key(key.key_index)
        await self._api_post("/queue/play")
        self.deck.update_queue_status(0, True)

    async def _handle_queue_pause(self, key: DeckKeyState) -> None:
        """Pause TTS queue."""
        self.deck.flash_key(key.key_index)
        await self._api_post("/queue/pause")
        self.deck.update_queue_status(0, False)

    async def _handle_queue_stop(self, key: DeckKeyState) -> None:
        """Stop TTS queue."""
        self.deck.flash_key(key.key_index)
        await self._api_post("/queue/stop")

    async def _handle_queue_clear(self, key: DeckKeyState) -> None:
        """Clear TTS queue."""
        self.deck.flash_key(key.key_index)
        await self._api_post("/queue/clear")

    async def _handle_volume_up(self, key: DeckKeyState) -> None:
        """Increase volume."""
        self.deck.flash_key(key.key_index)
        await self._api_json("/volume/up")

    async def _handle_volume_down(self, key: DeckKeyState) -> None:
        """Decrease volume."""
        self.deck.flash_key(key.key_index)
        await self._api_json("/volume/down")

    async def _handle_speed_up(self, key: DeckKeyState) -> None:
        """Increase speech speed."""
        self.deck.flash_key(key.key_index)
        await self._api_json("/tts/speed", {"delta": 0.1})

    async def _handle_speed_down(self, key: DeckKeyState) -> None:
        """Decrease speech speed."""
        self.deck.flash_key(key.key_index)
        await self._api_json("/tts/speed", {"delta": -0.1})

    async def _handle_select_voice(self, key: DeckKeyState) -> None:
        """Select a voice (param = voice ID)."""
        if not key.param:
            return
        self.deck.flash_key(key.key_index)
        await self._api_json("/voice/select", {"voice_id": key.param})

    # ─── UI handlers ────────────────────────────────────────

    async def _handle_open_queue_panel(self, key: DeckKeyState) -> None:
        """Open the queue panel window."""
        self.deck.flash_key(key.key_index)
        await self._api_post("/ui/queue-panel")

    async def _handle_open_settings(self, key: DeckKeyState) -> None:
        """Open settings window."""
        self.deck.flash_key(key.key_index)
        await self._api_post("/ui/settings")

    async def _handle_reload_config(self, key: DeckKeyState) -> None:
        """Reload application config."""
        self.deck.flash_key(key.key_index)
        await self._api_post("/config/reload")

    # ─── HTTP helper ────────────────────────────────────────

    async def _api_post(self, path: str, body: dict | None = None) -> None:
        await self._request(path, body, read_json=False)

    async def _api_json(self, path: str, body: dict | None = None) -> dict:
        return await self._request(path, body, read_json=True)

    async def _request(self, path: str, body: dict | None, *, read_json: bool) -> dict:
        import aiohttp

        origin = _local_origin(self.api_base)
        if not origin or not re.fullmatch(r"/[a-z0-9_-]+(?:/[a-z0-9_-]+)*", path):
            return {}
        try:
            if body and any(isinstance(v, str) and len(v) > _BODY_LIMIT for v in body.values()):
                return {}
            data = json.dumps(body or {}, ensure_ascii=False, allow_nan=False).encode("utf-8")
            if len(data) > _BODY_LIMIT:
                return {}
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=3), trust_env=False,
                cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False,
            ) as session:
                async with session.post(
                    origin + path, data=data, headers={"Content-Type": "application/json"},
                    allow_redirects=False,
                ) as resp:
                    if not read_json or not 200 <= resp.status < 300:
                        return {}
                    if resp.content_type != "application/json" or resp.headers.get("Content-Encoding", "identity") != "identity":
                        return {}
                    raw = bytearray()
                    async for chunk in resp.content.iter_chunked(4096):
                        if len(raw) + len(chunk) > _BODY_LIMIT:
                            return {}
                        raw.extend(chunk)
                    result = json.loads(raw.decode("utf-8"))
                    return result if isinstance(result, dict) else {}
        except Exception:
            logger.debug("Stream Deck local API request failed")
            return {}
