# VoxForge

**Multi-engine TTS chat reader for streamers**

Reads Twitch chat and speaks the messages — locally with Piper (fully
offline) or in the cloud with Edge TTS (315 voices, automatic Piper fallback
when the network drops).

![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![License](https://img.shields.io/badge/License-MIT-green)
![CI](https://github.com/Swellzyo192/VoxForge/actions/workflows/ci.yml/badge.svg)

## Features (proven)

Every claim below is backed by a slice script or the test suite:

- **Twitch chat → Piper** — local, fully offline speech synthesis
  (`scripts/test_vertical_slice.py`, live-verified).
- **Twitch chat → Edge TTS** — cloud engine with automatic fallback to Piper
  on network errors (`scripts/test_edge_slice.py`, live-verified).
- **315 Edge voices** — the real `edge_tts.list_voices()` catalog, cached on
  disk at `~/.cache/voxforge/edge_voices.json`.
- **17 curated Piper voices** — ONNX models, auto-downloaded on first use.
- **Device Code Flow authorization** — `scripts/setup_twitch.py`: browser
  activation code → token in `.env`, no manual OAuth wrangling.

## Not ready yet

- Simple GUI (PyQt6 code exists in the repo but is not wired into the proven slice)
- Hardware calibration (automatic engine recommendation by CPU/RAM)
- Kokoro engine
- OBS triggers
- Stream Deck integration
- YouTube / Kick chat listeners
- Plugin system

The repository also contains experimental code (GUI modules, OBS/Stream Deck
adapters, a FastAPI server, Docker files). None of it is integrated into or
proven by the slice scripts — treat it as work in progress.

## Engines

| Engine   | Type                 | Voices             | Offline |
|----------|----------------------|--------------------|---------|
| Piper    | local (ONNX)         | 17 curated voices  | yes     |
| Edge TTS | cloud (Microsoft)    | 315 (live catalog) | no      |

## Installation

### Requirements
- Python 3.11+
- Windows 10/11 (Linux partial support)

### Install

```bash
git clone https://github.com/Swellzyo192/VoxForge.git
cd VoxForge

# Install dependencies
pip install -e .

# Or with dev dependencies
pip install -e ".[dev]"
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

## Project structure

```
VoxForge/
├── src/voxforge/
│   ├── core/        # app entry, .env loader
│   ├── chat/        # Twitch listener (EventSub via twitchio)
│   ├── tts/         # engine adapters: piper_engine.py, edge_engine.py
│   ├── voices/      # voice model + registry
│   ├── ui/          # experimental PyQt6 GUI (not proven)
│   ├── obs/         # experimental OBS adapter (not proven)
│   ├── streamdeck/  # experimental Stream Deck adapter (not proven)
│   └── hardware/    # experimental hardware scanner (not proven)
├── scripts/         # slice scripts + setup_twitch.py
└── tests/           # pytest suite
```

## Tests

```bash
pip install -e ".[dev]"

# non-Qt suite (the exact same command CI runs)
pytest tests/ -q \
  --ignore=tests/unit/test_app.py \
  --ignore=tests/unit/test_cli.py \
  --ignore=tests/unit/test_main_window.py \
  --ignore=tests/unit/test_queue_panel.py \
  --ignore=tests/unit/test_theme.py \
  --ignore=tests/unit/test_toast.py \
  --ignore=tests/unit/test_voice_picker.py
```

**657 non-Qt tests pass.** The 7 Qt (PyQt6) test files are excluded: they hit
a known Qt object-lifecycle issue (`RuntimeError: wrapped C/C++ object of type
QWidget has been deleted`). The fix is in progress — they are not counted as
green until then. CI runs the same non-Qt command
(`.github/workflows/ci.yml`).

Tests marked `network` are skipped by default; run them explicitly with
`--run-network`.

## Development

```bash
pip install -e ".[dev]"

# Lint with ruff
ruff check src/
```

## License

MIT License — see [LICENSE](LICENSE) for details.

## Related

- [edge-tts](https://github.com/rany2/edge-tts) — Microsoft Edge TTS
- [piper](https://github.com/Rhasspy/piper) — fast local TTS
- [twitchio](https://github.com/TwitchIO/TwitchIO) — Twitch bot framework