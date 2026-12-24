"""Stream Deck action handler — bridges key presses to Lindoma operations."""

from __future__ import annotations

import logging
import asyncio
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from lindoma.streamdeck import StreamDeckManager, DeckKeyState, DeckAction

logger = logging.getLogger(__name__)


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
        obs_connection=None,
        tts_engine=None,
        voice_registry=None,
        api_base_url: str = "http://127.0.0.1:8080",
    ):
        self.deck = deck
        self.obs = obs_connection
        self.tts = tts_engine
        self.registry = voice_registry
        self.api_base = api_base_url.rstrip("/")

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
        logger.info("Stream Deck: switch to scene '%s'", key.param)
        self.deck.flash_key(key.key_index)

        if self.obs:
            # Use the OBS WebSocket client directly
            try:
                await self.obs.set_current_program_scene(key.param)
            except Exception as e:
                logger.error("OBS scene switch failed: %s", e)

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
            except Exception as e:
                logger.error("OBS stream toggle failed: %s", e)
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
            except Exception as e:
                logger.error("OBS recording toggle failed: %s", e)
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
            except Exception as e:
                logger.error("OBS virtual cam toggle failed: %s", e)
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
        """POST to the local API server."""
        import aiohttp

        url = f"{self.api_base}{path}"
        try:
            async with aiohttp.ClientSession() as session:
                await session.post(url, json=body or {}, timeout=aiohttp.ClientTimeout(total=3))
        except Exception as e:
            logger.debug("API call %s failed: %s", path, e)

    async def _api_json(self, path: str, body: dict | None = None) -> dict:
        """POST and return JSON response."""
        import aiohttp

        url = f"{self.api_base}{path}"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    url, json=body or {}, timeout=aiohttp.ClientTimeout(total=3)
                ) as resp:
                    return await resp.json()
        except Exception as e:
            logger.debug("API call %s failed: %s", path, e)
            return {}
