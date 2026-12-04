# VoxForge

**Multi-Engine TTS Chat Reader for Streamers**

2200+ voices from edge-tts, Piper, Kokoro, Azure, ElevenLabs.  
Hardware-aware recommendations. OBS-ready.

![VoxForge](https://img.shields.io/badge/Python-3.11%2B-blue)
![License](https://img.shields.io/badge/License-MIT-green)
![PyQt6](https://img.shields.io/badge/GUI-PyQt6-purple)

## Features

- **2200+ voices** — edge-tts (1500+), Piper (178), Kokoro (54)
- **Hardware scanner** — auto-recommends best engine for your system
- **Multi-platform** — Twitch, YouTube, Kick chat listeners
- **OBS-ready** — works as audio source or via HTTP API
- **Voice library** — search, filter, rate, favorite voices
- **Profanity filter** — configurable banned words list
- **Local-first** — Piper/Kokoro work fully offline
- **Open source** — MIT license, free forever

## Architecture

### Project Structure

```
VoxForge/
├── main.py                  # Entry point (test)
├── pyproject.toml           # Dependencies + build config
├── src/voxforge/
│   ├── core/                # App (CLI, API, config)
│   ├── ui/                  # PyQt6 GUI (WinUI3 style)
│   │   ├── main_window.py   # Main window + toast animations
│   │   ├── voice_picker.py  # Voice picker cards
│   │   ├── queue_panel.py   # Queue panel
│   │   ├── toast.py         # Toast notification system
│   │   ├── theme.py         # WinUI3 color palette + QSS
│   │   └── __init__.py
│   ├── tts/                 # TTS engine adapters
│   │   ├── edge_engine.py   # Microsoft Edge TTS (cloud)
│   │   ├── piper_engine.py  # Piper TTS (ONNX, local)
│   │   ├── kokoro_engine.py # Kokoro-82M TTS (local)
│   │   ├── base.py          # Base TTS engine
│   │   ├── _base_types.py   # TTSEngine Protocol + BaseEngine ABC
│   │   ├── audio_pipeline.py # Audio queue, mixing, ducking, crossfade
│   │   ├── instance_manager.py # TTS instance lifecycle (idle/active/shutdown)
│   │   └── __init__.py
│   ├── voices/              # Voice registry + search/filter
│   │   ├── model.py         # Voice model + filter dataclass
│   │   └── registry.py      # VoiceRegistry (discover, cache, rate)
│   ├── hardware/            # Hardware scanner + engine recommendations
│   └── chat/                # Chat platform listeners (Twitch, YouTube, Kick)
├── tests/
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
| `voxforge/tts/` | TTS engine adapters (edge-tts, Piper, Kokoro) |
| `voxforge/voices/` | Voice registry with search/filter/rating |
| `voxforge/hardware/` | Hardware scanner + engine recommendations |
| `voxforge/chat/` | Chat platform listeners (Twitch, YouTube, Kick) |
| `voxforge/ui/` | PyQt6 GUI (voice picker, queue panel) |
| `voxforge/core/` | Main app entry point |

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
- [x] Voice registry with search/filter/rating/favorites
- [x] Hardware profiler with performance scoring
- [x] Chat listeners (Twitch, YouTube, Kick)
- [x] UI: WinUI3 theme + MainWindow
- [x] UI: VoiceCard + VoicePicker + QueueCard widgets
- [x] Toast notifications + animations
- [x] HTTP API server (port 8080)
- [x] OBS integration (HTTP API triggers)
- [x] Stream Deck integration (USB HID + WebSocket)
- [x] Audio pipeline (mixing, ducking, crossfade, volume control)
- [x] TTS instance manager (idle/active/shutdown lifecycle)
- [x] Multi-instance TTS with routing & queue management
- [x] Profanity filter
- [x] 53+ languages (Piper) + 80+ languages (edge-tts)

### 🚧 In Progress

- [ ] GUI polish (Qt6 styling)
- [ ] Docker support

### 📋 Planned

- [ ] OBS plugin (Phase 2 — native WebSocket)
- [ ] Mobile panel (web-based)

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
