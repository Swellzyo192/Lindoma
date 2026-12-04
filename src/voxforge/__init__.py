"""
VoxForge — Multi-engine TTS chat reader for streamers.

2200+ voices from edge-tts, Piper, Kokoro, Azure, ElevenLabs.
Hardware-aware recommendations. OBS-ready.

Architecture:
  Core app (Python/PyQt6) with HTTP API (localhost:8080)
  Chat → TTS Queue → Audio → OBS
  Each TTS engine = independent adapter
"""

__version__ = "0.1.0"
