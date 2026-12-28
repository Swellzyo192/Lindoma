# Lindoma

**Multi-engine TTS chat reader for streamers**

Reads Twitch or YouTube live chat and speaks the messages: offline with Piper, Kokoro
or Silero, or in the cloud with Edge TTS, which falls back to Piper when the network drops.

![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![License](https://img.shields.io/badge/License-MIT-green)
![CI](https://github.com/Swellzyo192/Lindoma/actions/workflows/ci.yml/badge.svg)
![Release](https://img.shields.io/github/v/release/Swellzyo192/Lindoma?label=release)

## Download

The portable build for Windows 10/11 x64 needs no installation and brings its own Python:
[all releases](https://github.com/Swellzyo192/Lindoma/releases). Each release page lists the
changes and the SHA-256 of the archive. Unpack it and start `Lindoma.exe`; updating and the
Windows warning about an unsigned program are described in [PORTABLE.md](PORTABLE.md).

## About the name

**Lindóma** is an Elvish-inspired name, pronounced *LIND-oh-mah* with the
stress on the second syllable. It is the project's name; no specific Elvish
translation is claimed.

## Desktop interface

The desktop uses PyQt6 with Windows 11 / WinUI 3-inspired light and dark Fluent themes,
not a native WinUI framework port. Appearance settings offer five accent palettes and
are saved per profile. See the [manual interface checklist](docs/gui-controls.md).

## Features

- **Twitch and YouTube live chat**: paste a channel name or a link.
- **Twitch sign-in** through the browser, without registering an application.
- **454 voices** in six engines, see [Engines](#engines), and
  [own Piper and Kokoro voices](docs/model-downloads.md#own-voices).
- **Queue** with pause, skip and clear. Skip stops the message that is being spoken.
- **Filters**: links, repeated messages of one user, blocked words, length and age of a message.
- **Test chat** to try a voice without a stream, and a history of the last 100 messages.
- **Volume and speed** of each voice, a separate output device for OBS.
- **Stress dictionary** for the Russian voices of Piper, Kokoro RU and Silero.
- **Interface** in Russian and English, light and dark.
- **Experimental: voice effect** through an RVC model on a separate local server.
- **Experimental: HTTP API and mobile panel**, local only. The desktop mode does not start a
  listener; use `python -m lindoma.cli --headless` for local testing. Loopback, Host and
  Origin checks do not authenticate a caller: do not publish or forward the port and do not
  put it behind a reverse proxy. See
  [security boundaries and release checks](docs/security-hardening.md).

## Not ready yet

- OBS triggers — the code is real, but only tested against a mocked OBS
  connection; no live OBS run has proven it
- Stream Deck integration — the code is real, but not proven on hardware
- HTTP API `/obs/*` and Stream Deck endpoints — stubbed in tests, not proven live
- Kick chat listener — not implemented; Twitch and YouTube are live
- Plugin system
- Hotkeys, sound-alerts, OBS-live — the next extended-mode slices, not
  implemented yet

The remaining experimental code (OBS/Stream Deck adapters, the
HTTP API's `/obs/*` wiring, Docker files) is marked experimental in its module
docstring — treat it as work in progress.

## Engines

| Engine | Runs | Voices | Languages | Size | Licence of the voices |
|--------|------|--------|-----------|------|-----------------------|
| Piper | offline | 17 | several | one model per voice | set by each voice |
| Kokoro | offline | 54 | several, no Russian | 337 MiB | Apache-2.0 |
| Kokoro RU | offline | 3 | Russian | 265 MiB | OpenRAIL |
| Silero v5.6 RU | offline | 5 | Russian | separate CPU runtime | CC BY-NC-SA 4.0, **non-commercial** |
| Silero CIS | offline | 60 | 20, including Russian | 124 MiB and the runtime | MIT |
| Edge TTS | Microsoft cloud | 315 | many | no download | service of Microsoft |

Offline engines need the internet once, to download the voice in the **Catalog**.
Installation, licences and use without internet for Silero: [docs/silero.md](docs/silero.md).

## Installation

### Requirements
- Python 3.11+
- Windows 10/11 (Linux partial support)

### Install

```bash
git clone https://github.com/Swellzyo192/Lindoma.git
cd Lindoma

# Install dependencies
pip install -e .

# Or with dev dependencies
pip install -e ".[dev]"
```

### Twitch credentials (chat slice)

The Twitch chat listener reads the chat via EventSub websocket (twitchio 3.x).
Anonymous chat reading is **not** supported by twitchio 3.x — a user access
token with the `user:read:chat` scope is required.

**In the application:** press **Sign in to Twitch** («Войти в Twitch») and approve the access
in the browser. Lindoma has its own registered application, so no Client ID is needed. If the
browser cannot return to Lindoma, use the sign-in with a code; the window also accepts an own
Client ID of a **Public** application from <https://dev.twitch.tv/console/apps>.

**From the console:** `python scripts/setup_twitch.py`. It keeps the previous credentials
unless you confirm the replacement (`--yes` confirms it in advance).

On Windows the tokens are stored in the Windows Credential Manager of the current user, on
POSIX in the private `.env` of the profile (mode 0600). They are never printed. Lindoma renews
them when they expire or Twitch rejects them.

**Manual alternative:** supply a complete pair of process environment
variables, `LINDOMA_TWITCH_CLIENT_ID` and `LINDOMA_TWITCH_TOKEN` (user token
with `user:read:chat`). Those credentials override persisted credentials
and are not rewritten or automatically renewed. Do not commit credentials.
On POSIX a user-owned private `.env` is also supported.

**Existing Windows plaintext profile:** sign in again with **Sign in to Twitch**,
or explicitly import the previous local file with
`python -m lindoma.core.setup_twitch --migrate-legacy PATH_TO_OLD_ENV`.
For a portable profile launch `setup_twitch.bat --migrate-legacy PATH_TO_OLD_ENV`
from that bundle. The command leaves the old file untouched; after confirming
the new sign-in, remove or secure the old copy yourself. If it was shared,
revoke it in Twitch and authorize again. A portable Windows folder does not
carry Twitch credentials to another user, machine, or folder; configure Twitch
there rather than copying the old plaintext file.

Run the vertical slice (chat → Piper → audio):

```bash
python scripts/test_twitch_slice.py --channel <name> [--voice ru_RU-irina-medium] [--max 5]
```

### Edge TTS slice (cloud engine)

`scripts/test_edge_slice.py` exercises the Edge TTS engine end to end: the
real voice catalog (`edge_tts.list_voices()`, 300+ voices, cached on disk at
`~/.cache/lindoma/edge_voices.json`), MP3 → 16-bit PCM WAV decoding via
soundfile, and audio playback with timings. On a network error it falls back
to Piper with the same phrase.

```bash
python scripts/test_edge_slice.py [--voice ru-RU-SvetlanaNeural] [--text "..."] [--speed 1.0]
```

Exit code 2 means synthesis worked but no audio output device was available.

## Project structure

```
Lindoma/
├── src/lindoma/
│   ├── core/        # app entry, .env loader
│   ├── chat/        # listeners: Twitch (EventSub) + YouTube
│   ├── tts/         # engine adapters: Piper, Edge, Kokoro, Kokoro RU, Silero
│   ├── voices/      # voice model + registry
│   ├── ui/          # PyQt6 desktop interface
│   ├── obs/         # experimental OBS adapter (not proven)
│   ├── streamdeck/  # experimental Stream Deck adapter (not proven)
│   └── hardware/    # hardware calibration — measured, covered by tests
├── scripts/         # slice scripts + setup_twitch.py
└── tests/           # pytest suite
```

## Tests

```bash
pip install -e ".[dev]"

# the exact command CI runs (Qt tests run headless via the offscreen QPA plugin)
QT_QPA_PLATFORM=offscreen pytest tests/ -q -rs
```

The full suite passes in CI, including the PyQt6 tests, which run headless via
`QT_QPA_PLATFORM=offscreen` (CI installs the headless Qt system libraries and
verifies the PyQt6 import before the suite runs). Network tests are skipped; run
them explicitly with `--run-network`. CI runs the same command
(`.github/workflows/ci.yml`).

## Logs and diagnostics

Lindoma writes a structured **JSON Lines** log — one JSON object per event — to
`runtime.log`. It rotates at 10 MB and keeps 5 backups (`runtime.log.1` …
`runtime.log.5`), so a long E2E run can never fill the disk.

**Where the log lives.** The path comes from `UserDataPaths`, never from a
hard-coded `~/.config/lindoma`:

| Mode | Log location |
| --- | --- |
| normal | `~/.config/lindoma/logs/runtime.log` (on Windows: `%APPDATA%`) |
| portable (`lindoma --portable <root>`) | `<root>/logs/runtime.log` |

**Changing the level.** `LINDOMA_LOG_LEVEL` accepts `DEBUG`, `INFO` (default),
`WARNING`, `ERROR`:

```bash
LINDOMA_LOG_LEVEL=DEBUG lindoma --portable ./bundle
```

The console handler only shows `WARNING` and above, so the GUI and terminal stay
quiet; the file always gets everything at or above the configured level.

**What is logged.** Events carry `ts` (ISO-8601), `event` and a per-process
`session_id`. Alongside chat/synthesis/playback timings there are reconnects,
voice downloads, `system_health` every 60 s (memory, CPU, queue depth) and
`session_started`/`session_stopped`.

**Privacy.** Regular chat events keep `text_length` and, when available, the
local `message_id` for correlation. Viewer names, channel names, raw text and
stable text fingerprints are omitted from ordinary logs. Full text is written
only when the level is set to `DEBUG` **and** `logging.log_full_text` is literally
`true` in `settings.json` (off by default); chat and viewer identifiers remain
omitted. Credential fields are masked. Do not share raw logs, particularly those
from explicit full-text mode; use the restricted diagnostic export instead.

**Analysing a run.**

```bash
# a single file, or a whole directory (includes rotated backups)
python scripts/analyze_logs.py ~/.config/lindoma/logs/runtime.log
python scripts/analyze_logs.py ./bundle/logs --json
```

It reports message count and rate, synthesis/playback latency (p50/p95/p99),
error rate by type, reconnect count and reasons, fallback count and the memory
trend with a cheap leak check. `--json` prints the same report machine-readable;
the exit code is 0 either way. Queue age (`age_at_dequeue`) and total latency
(`total_latency`) are reported as separate p50/p95 buckets.

**Runtime policies.** Two deadlines protect a live chat: messages older than
`max_queue_age_s` (default 20 s) are dropped at dequeue (`reason=stale`,
visible in the log), and every synthesis call runs under `synthesis_timeout_s`
(default 10 s) — Edge over the deadline falls back to piper, piper/kokoro over
it fail with `error_type=Timeout` and the message is skipped. Both keys live in
`settings.json`.

## Development

```bash
pip install -e ".[dev]"

# Lint with ruff
ruff check src/
```

## OBS Audio Setup

Lindoma can send its TTS output to a **specific output device** instead of the
system default, so a streamer can capture the voice in OBS separately from the
game audio. Pick the device in the **Output device** list of the Stream page (the
first entry, *System default*, keeps the OS default). The selection is saved to
`~/.config/lindoma/settings.json` and re-applied at startup; if the saved device
disappears, Lindoma falls back to the default and warns in the status line. The
same device is used for voice-preview playback.

Three ways to get the voice into OBS without mixing it with the game:

### Variant 1 — Virtual Audio Cable (recommended)

Route the voice into a virtual cable that OBS reads as a microphone/aux input.

1. Install [VB-Cable](https://vb-audio.com/Cable/) or VoiceMeeter — this adds a
   *CABLE Input* / *CABLE Output* pair of devices.
2. In Lindoma, set **Output device** to **CABLE Input** — the voice is played
   into the virtual cable.
3. In OBS, add a source → **Audio Input Capture** and choose **CABLE Output**.
4. The TTS voice now rides its own channel while the game stays on the main
   (Desktop Audio) path.

### Variant 2 — OBS Application Audio Capture (OBS 28+)

No extra hardware or virtual cable needed.

1. In Lindoma, leave **Output device** on *System default* (or your headphones).
2. In OBS, add a source → **+** → **Application Audio Capture**.
3. Select the **pythonw.exe** process of the Lindoma window: `Lindoma.exe` only starts it.
4. OBS captures only Lindoma's audio, separate from Desktop Audio (the game).

### Variant 3 — Audio Monitor (advanced)

Hear the TTS yourself while it also reaches the stream.

1. In Lindoma, set **Output device** to a virtual device (e.g. *CABLE Input*).
2. In OBS, open *Advanced Audio Properties*, find the capture source for that
   device, and set **Audio Monitoring** to *Monitor and Output*.
3. In OBS *Settings → Audio → Advanced → Monitoring Device*, pick your real
   headphones.
4. The streamer hears the TTS in the headphones while viewers hear it in the
   stream; the game audio is unaffected.

Either way, the game audio stays on the default/desktop path and the TTS voice
is a separate OBS source you can mix, duck, or mute independently.

## Preview Generation

The voice catalog can be paired with short audio samples so you can hear a
voice before downloading its model. `scripts/generate_previews.py` reads the
community index (`src/lindoma/voices/voice_index.json`), synthesises a ~3-5
second sample per voice and writes it to `previews/<voice_id>.wav` as
16 kHz / 16-bit / mono WAV.

- **piper** voices download their local ONNX model on first use (cached under
  `~/.cache/lindoma/piper`) and are synthesised locally.
- **edge** voices stream through `edge_tts.Communicate()` (no local model).

Existing previews are skipped unless you pass `--force`. A failing voice (missing
model, network drop, decode error) is logged and never aborts the run.

```bash
python scripts/generate_previews.py  # for all voices
python scripts/generate_previews.py --voice en_US-lessac-medium  # for a single voice
python scripts/generate_previews.py --force  # regenerate all
```

Generated `*.wav` files are ignored by git (see `previews/.gitignore`) — they are
large and regenerated on demand.

## License

MIT License — see [LICENSE](LICENSE) for details.

## Related

- [edge-tts](https://github.com/rany2/edge-tts) — Microsoft Edge TTS
- [piper](https://github.com/Rhasspy/piper) — fast local TTS
- [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) — local Kokoro TTS
- [twitchio](https://github.com/TwitchIO/TwitchIO) — Twitch bot framework
