"""
Lindoma — Multi-engine TTS chat reader for streamers.

423 catalog voice profiles: 17 Piper + 57 Kokoro (including 3 Russian)
+ 315 Edge TTS + 34 optional Silero voices (including CIS).
Hardware-aware recommendations. OBS / Stream Deck adapters are experimental.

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
  lindoma.chat     — Chat listeners (Twitch implemented; YouTube/Kick not yet)
  lindoma.hardware — Hardware profiler
  lindoma.core     — App + HTTP API server
  lindoma.portable — Portable packaging & launcher
  lindoma.cli      — CLI interface
"""

__version__ = "0.5.3rc1"
