# VoxForge

**Multi-Engine TTS Chat Reader for Streamers**

2200+ voices from edge-tts, Piper, Kokoro, Azure, ElevenLabs.  
Hardware-aware recommendations. OBS-ready.

![VoxForge](https://img.shields.io/badge/Python-3.11%2B-blue)
![License](https://img.shields.io/badge/License-MIT-green)
![PyQt6](https://img.shields.io/badge/GUI-PyQt6-purple)

## Features

- **2200+ voices** — edge-tts (1500+), Piper (178), Kokoro (54)
- **Multi-instance support** — InstanceManager, TTSInstance, per-voice config, auto-speaker
- **Docker support** — multi-stage build, docker-compose, healthcheck, non-root user
- **Hardware-aware recommendations** — auto-recommends best engine for your system
- **Multi-platform** — Twitch, YouTube, Kick chat listeners
- **OBS integration** — WebSocket client, trigger engine, scene/media control, browser source
- **Stream Deck support** — 3 key layouts, action handler, image/label support
- **Voice library** — search, filter, rate, favorite voices
- **Profanity filter** — configurable banned words list
- **Local-first** — Piper/Kokoro work fully offline
- **HTTP API** — FastAPI server for OBS/Stream Deck/external control
- **Mobile panel** — Web-based queue control, served at /mobile/panel
- **Open source** — MIT license, free forever

## Architecture

### Project Structure

```
VoxForge/
├── main.py                  # Entry point (test)
├── pyproject.toml           # Dependencies + build config
├── src/voxforge/
│   ├── core/                # App (CLI, API, config)
│   │   ├── app.py           # Main application entry
│   │   ├── cli.py           # CLI interface
│   │   └── server.py        # FastAPI HTTP API server (OBS/Stream Deck)
│   ├── obs/                 # OBS WebSocket client + trigger engine
│   │   ├── __init__.py      # OBSConnection, triggers, browser source
│   ├── streamdeck/          # Stream Deck integration
│   │   ├── __init__.py      # StreamDeckManager, layouts, key states
│   │   └── actions.py       # Action handler (OBS/TTS routing)
│   ├── ui/                  # PyQt6 GUI (WinUI3 style)
│   │   ├── main_window.py   # Main window + toast animations
│   │   ├── voice_picker.py  # Voice picker cards
│   │   ├── queue_panel.py   # Queue panel
│   │   ├── toast.py         # Toast notification system
│   │   ├── theme.py         # WinUI3 color palette + QSS
│   │   ├── __init__.py
│   │   └── static/          # Static web assets
│   │       └── mobile-panel.html  # Mobile queue control panel
│   ├── tts/                 # TTS engine adapters
│   │   ├── edge_engine.py   # Microsoft Edge TTS (cloud)
│   │   ├── piper_engine.py  # Piper TTS (ONNX, local)
│   │   ├── kokoro_engine.py # Kokoro-82M TTS (local)
│   │   ├── instance.py      # Multi-instance manager + TTSInstance
│   │   └── base.py          # Base TTS engine
│   ├── voices/              # Voice registry + search/filter
│   │   ├── model.py         # Voice model + filter dataclass
│   │   └── registry.py      # VoiceRegistry (discover, cache, rate)
│   ├── hardware/            # Hardware scanner + engine recommendations
│   └── chat/                # Chat platform listeners (Twitch, YouTube, Kick)
├── tests/
│   ├── test_core.py         # Core, TTS, voice registry tests
│   ├── test_streamdeck.py   # Stream Deck manager + layout tests
│   ├── test_streamdeck_actions.py  # Action handler tests
│   └── conftest.py          # Test fixtures
└── docs/
```

```
┌─────────────────┐
│  Chat TTS App   │  ← Core (Python/PyQt6 + HTTP API)
└────────┬────────┘
         │ audio
         ▼
┌────────┴────────┐
│      OBS        │  ← Browser Source + Audio Capture
└─────────────────┘
```

### Core Components

| Component | Description |
|-----------|-------------|
| `voxforge/tts/` | TTS engine adapters (edge-tts, Piper, Kokoro) + **multi-instance manager** |
| `voxforge/voices/` | Voice registry with search/filter/rating |
| `voxforge/hardware/` | Hardware scanner + engine recommendations |
| `voxforge/chat/` | Chat platform listeners (Twitch, YouTube, Kick) |
| `voxforge/ui/` | PyQt6 GUI (voice picker, queue panel, toasts) |
| `voxforge/core/` | Main app entry + FastAPI HTTP server |
| `voxforge/obs/` | OBS WebSocket client, trigger engine, browser source |
| `voxforge/streamdeck/` | Stream Deck manager + action routing |
| `Dockerfile` | Multi-stage container build |
| `docker-compose.yml` | Production deployment config |

## Installation

### Requirements
- Python 3.11+
- Windows 10/11 (Linux/macOS partial support)

### Install

```bash
# Clone repository
git clone https://github.com/Swellzyo192/VoxForge.git
cd VoxForge

# Install dependencies
pip install -e .

# Or with dev dependencies
pip install -e ".[dev]"

# Optional: install specific engines
pip install -e ".[obs,elevenlabs,azure]"
```

### Build executable (PyInstaller)

```bash
# One-dir build
pyinstaller --onedir --windowed \
    --name=VoxForge \
    --add-data="src/voxforge/ui:voxforge/ui" \
    main.py

# One-file build (slower)
pyinstaller --onefile \
    --name=VoxForge \
    --icon=assets/icon.ico \
    main.py
```

### Run

```bash
python -m voxforge.core.app
# or
voxforge
```

### Twitch credentials (chat slice)

The Twitch chat listener reads the chat via EventSub websocket (twitchio 3.x).
Anonymous chat reading is **not** supported by twitchio 3.x — a user access
token with the `user:read:chat` scope is required.

**Recommended: automatic setup via Device Code Flow** (`scripts/setup_twitch.py`):

1. Register an application at <https://dev.twitch.tv/console/apps>
   (name it something like **VoxForge**; the Client ID is not a secret).
2. Run the setup script:

   ```bash
   python scripts/setup_twitch.py --client-id <your-client-id>
   ```

   The script prints an activation URL and a user code — open it in your
   browser and click «Authorize». It then fetches the token by itself, writes
   `VOXFORGE_TWITCH_CLIENT_ID` and `VOXFORGE_TWITCH_TOKEN` into `.env` and
   validates the result. The token is never printed to the screen.
   Without `--client-id`, the script reads `VOXFORGE_TWITCH_CLIENT_ID` from
   the environment or asks once interactively. Existing `.env` values are
   never overwritten without confirmation (`--yes` forces replacement).

**Manual alternative:** obtain a user access token with the `user:read:chat`
scope (e.g. via <https://twitchtokengenerator.com> or a manual OAuth flow)
and put both values into `.env` (copy `.env.example` → `.env`). The `oauth:`
prefix is stripped automatically if present. Never commit `.env`; real
environment variables take precedence over the file.

Run the vertical slice (chat → Piper → audio):

```bash
python scripts/test_twitch_slice.py --channel <name> [--voice ru_RU-irina-medium] [--max 5]
```

### Edge TTS slice (cloud engine)

`scripts/test_edge_slice.py` exercises the Edge TTS engine end to end: the
real voice catalog (`edge_tts.list_voices()`, 300+ voices, cached on disk at
`~/.cache/voxforge/edge_voices.json`), MP3 → 16-bit PCM WAV decoding via
soundfile, and audio playback with timings. On a network error it falls back
to Piper with the same phrase.

```bash
python scripts/test_edge_slice.py [--voice ru-RU-SvetlanaNeural] [--text "..."] [--speed 1.0]
```

Exit code 2 means synthesis worked but no audio output device was available.

## Usage

### Quick Start

1. **Select a voice** — browse the library, filter by language/source
2. **Connect a channel** — enter Twitch/YouTube/Kick channel name
3. **Start** — messages from chat will be queued and spoken

### Voice Library

```python
from voxforge.voices.registry import VoiceRegistry

registry = VoiceRegistry()

# Get all voices
all_voices = registry.get_all_voices()

# Filter by language
russian_voices = registry.get_voices_by_language("ru")

# Search
filtered = registry.filter_voices(VoiceFilter(language="en", source="edge"))

# Rate a voice
registry.set_rating("en-US-AvaMultilingualNeural", 5.0)

# Favorite
registry.favorite_voice("ru-RU-SvetlanaNeural")
```

### Hardware Scanner

```python
from voxforge.hardware.scanner import HardwareScanner

scanner = HardwareScanner()
info = scanner.scan()
profile = scanner.recommend(info)

print(f"Recommended profile: {profile.value}")
print(scanner.get_engine_recommendations(profile))
```

### HTTP API (for OBS/Stream Deck)

```bash
# Get all voices
curl http://localhost:8080/api/voices

# Speak a message
curl -X POST http://localhost:8080/api/speak \
  -H "Content-Type: application/json" \
  -d '{"text": "Hello world", "voice": "en-US-AvaMultilingualNeural"}'

# Create a new TTS instance (different voice)
curl -X POST http://localhost:8080/instances/create \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Streamer Voice 2",
    "voice_id": "ru-RU-SvetlanaNeural",
    "source": "edge",
    "volume": 0.8,
    "priority": "high"
  }'

# List all instances
curl http://localhost:8080/instances

# Speak using a specific instance
curl -X POST http://localhost:8080/instances/speak \
  -H "Content-Type: application/json" \
  -d '{"text": "Привет, мир!", "voice": "ru-RU-SvetlanaNeural", "instance_id": "<id>"}'

# Pause/Resume
curl -X POST http://localhost:8080/api/queue/pause
curl -X POST http://localhost:8080/api/queue/resume

# Clear queue
curl -X POST http://localhost:8080/api/queue/clear
```

## Comparison with RutonyChat

| Feature | VoxForge | RutonyChat |
|---------|----------|------------|
| Voices | 2200+ (edge + Piper + Kokoro) | 20 (SAPI Windows) |
| Quality | Neural (edge-tts) | Robotic (SAPI) |
| Languages | 53+ (Piper) + 80+ (edge-tts) | Only Russian |
| Offline | ✅ Piper/Kokoro | ❌ Steam required |
| Platform | Twitch/YouTube/Kick | Twitch/YouTube/GG |
| OBS | Audio source + HTTP API | Browser Source only |
| License | MIT (open source) | Proprietary |
| Price | Free | Paid (Steam) |

## Engine Comparison

| Engine | Voices | Type | Quality | CPU Impact | RAM Impact |
|--------|--------|------|---------|------------|------------|
| edge-tts | 1500+ | Cloud | ★★★★★ | None | 10MB |
| Piper | 178 | Local | ★★★★☆ | Low (1-3%) | 200MB |
| Kokoro | 54 | Local | ★★★★★ | Medium (10-20%) | 800MB |

## Roadmap

### ✅ Completed

- [x] Core app structure
- [x] TTS engine adapters (edge-tts, Piper, Kokoro)
- [x] Voice registry with search/filter/favorites/rating
- [x] Hardware profiler with performance scoring
- [x] Chat listeners (Twitch, YouTube, Kick)
- [x] UI: WinUI3 theme + MainWindow + VoiceCard + QueueCard
- [x] Toast notifications + animations
- [x] HTTP API server (FastAPI, 40+ endpoints)
- [x] OBS integration (trigger engine, browser source, HTTP API triggers)
- [x] Stream Deck integration (USB HID + WebSocket, 3 key layouts)
- [x] Audio pipeline (mixing, ducking, crossfade, volume control)
- [x] TTS Instance Manager (multi-instance lifecycle, idle/active/shutdown)
- [x] Multi-instance TTS with per-voice config + auto-speaker
- [x] Instance API: /instances, /instances/create, /instances/speak
- [x] Mobile panel (web-based queue control at /mobile/panel)
- [x] Docker support (multi-stage build, docker-compose, healthcheck)
- [x] Profanity filter
- [x] 53+ languages (Piper) + 80+ languages (edge-tts)
- [x] 827 tests passing (core, instances, API, OBS triggers, Stream Deck, engines, theme, hardware)

### 🚧 In Progress

- [ ] GUI polish (Qt6 styling refinements)

### 📋 Planned

- [ ] OBS plugin (native WebSocket — Phase 2)
- [ ] Voice model training — Fine-tune Kokoro for streamer voice cloning
- [ ] Plugin system — Extension API for custom actions/sources
- [ ] Advanced queue management — Priority levels, sound alerts, cooldown timers
- [ ] GUI instance panel — In-app UI for managing TTS instances

## Development

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run tests
pytest tests/

# Lint with ruff
ruff check src/

# Build executable
pyinstaller --onefile --name=voxforge src/voxforge/core/app.py
```

## License

MIT License — see [LICENSE](LICENSE) for details.

## Related

- [edge-tts](https://github.com/rany2/edge-tts) — Microsoft Edge TTS
- [piper](https://github.com/rhasspy/piper) — Fast local TTS
- [Kokoro](https://github.com/hexgrad/Kokoro-82M) — High-quality local TTS
- [tmi.py](https://github.com/tulir/tmi.py) — Twitch IRC client
- [PyQt6](https://www.riverbankcomputing.com/software/pyqt/) — GUI framework
