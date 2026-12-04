"""
VoxForge — Multi-engine TTS chat reader for streamers.

2200+ voices from edge-tts, Piper, Kokoro, Azure, ElevenLabs.
Hardware-aware recommendations. OBS-ready. Stream Deck-ready.

Architecture:
  Core app (Python/PyQt6) with HTTP API (localhost:8080)
  Chat → TTS Queue → Audio → OBS
  Each TTS engine = independent adapter

Modules:
  voxforge.tts      — TTS engine adapters (edge, piper, kokoro)
  voxforge.voices   — Voice registry & search
  voxforge.obs      — OBS WebSocket client + triggers
  voxforge.streamdeck — Stream Deck integration (USB HID/WS)
  voxforge.ui       — PyQt6 UI (MainWindow, QueueCard, etc.)
  voxforge.chat     — Chat listeners (Twitch, YouTube, Kick)
  voxforge.hardware — Hardware profiler
  voxforge.core     — App + HTTP API server
  voxforge.portable — Portable packaging & launcher
  voxforge.cli      — CLI interface
"""

__version__ = "0.1.0"
