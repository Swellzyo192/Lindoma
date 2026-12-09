"""
Lindoma — Multi-engine TTS chat reader for streamers.

2200+ voices from edge-tts, Piper, Kokoro, Azure, ElevenLabs.
Hardware-aware recommendations. OBS-ready. Stream Deck-ready.

Architecture:
  Core app (Python/PyQt6) with HTTP API (localhost:8080)
  Chat → TTS Queue → Audio → OBS
  Each TTS engine = independent adapter

Modules:
  lindoma.tts      — TTS engine adapters (edge, piper, kokoro)
  lindoma.voices   — Voice registry & search
  lindoma.obs      — OBS WebSocket client + triggers
  lindoma.streamdeck — Stream Deck integration (USB HID/WS)
  lindoma.ui       — PyQt6 UI (MainWindow, QueueCard, etc.)
  lindoma.chat     — Chat listeners (Twitch, YouTube, Kick)
  lindoma.hardware — Hardware profiler
  lindoma.core     — App + HTTP API server
  lindoma.portable — Portable packaging & launcher
  lindoma.cli      — CLI interface
"""

__version__ = "0.1.0"
