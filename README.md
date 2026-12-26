# Lindoma

**Multi-engine TTS chat reader for streamers**

Reads Twitch or YouTube live chat and speaks the messages — locally with
Piper or Kokoro (fully offline) or in the cloud with Edge TTS (315 voices,
automatic Piper fallback when the network drops).

This source also adds an optional local Russian Silero v5.6 engine. See
[Silero installation, licensing and validation](docs/silero.md).

![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![License](https://img.shields.io/badge/License-MIT-green)
![CI](https://github.com/Swellzyo192/Lindoma/actions/workflows/ci.yml/badge.svg)
![Release](https://img.shields.io/github/v/release/Swellzyo192/Lindoma?label=release)

## Latest Release

**v0.5.0** (2026-12-21) — [GitHub Release](https://github.com/Swellzyo192/Lindoma/releases/tag/v0.5.0):
Twitch refresh token with rotation and thread-safe single refresh,
reauth_required on failure, three keys in .env via atomic merge. Archive SHA256:
`42b4280bf144923045fab8376dc254fc8f475cb8994f4c9e1741de26a002832d`, size
198,333,041 bytes.

Public pre-releases after v0.5.0: **v0.5.1-rc1 … v0.5.1-rc4** (2026-12-22 …
2026-12-25: queued synthesis, Silero v5.6 engine, session restore, link-filter
hardening, 200 ms playback buffer) and the current **0.5.3rc1 UX-fixed**
prerelease — build ID `56cc09f396c7` — which keeps every rc4 feature and adds
the GUI/UX fixes listed below. Downloads:
[v0.5.3rc1 release assets](https://github.com/Swellzyo192/Lindoma/releases/tag/v0.5.3rc1).

Known limitations of 0.5.3rc1: the Russian Silero v5.6 model cannot synthesize
Latin-script text (mixed-script chat lines are dropped by model_input with a
diagnostic counter — reproducible, model property rather than a code defect);
machine-state-dependent tests require a clean runner; the CI wheel-smoke
expects the exact bundled voice catalog (5 v5.6 RU + 29 CIS RU voices).

**v0.4.1** — withdrawn, never published; see v0.4.2.

## 0.5.3rc1 UX-fixed (GUI/UX)

- Catalog: a failed scan can retry and filter results without shrinking the
  package list; empty RVC discovery no longer offers a missing model.
- Sources: empty lists hide cleanly and cancel is explained; a failed manual
  scan keeps the selection and draft without allowing speech.
- Language filter: a popup with no matches keeps the current selection.
- Settings: every stepper mirrors its sibling (readonly/disabled state and the
  real increment), rate steps follow the editor lock with visible symbols, and
  chat-limit actions are visibly marked and reachable.
- Toasts wrap long text and keep the close glyph inside the bubble.
- Windows: settings navigation no longer inflates the initial small window;
  compact-bound connections keep account controls reachable; tab scrollers
  have rendered arrows.
- Auth: actions follow the sign-in phase and an expired device code is
  replaced instead of sticking.
- A late voice snapshot no longer renders after the dialog is closed or
  reopened; error status retints while an explicit custom color survives.

## Download

Portable build (bundled Python, no install):
[Lindoma-Portable-v0.5.0.zip — release v0.5.0](https://github.com/Swellzyo192/Lindoma/releases/tag/v0.5.0).
Latest prerelease: **0.5.3rc1 UX-fixed** (build ID `56cc09f396c7`,
[download](https://github.com/Swellzyo192/Lindoma/releases/tag/v0.5.3rc1)).
Published stable release: **0.5.0**. System requirements: Windows 10/11 x64,
internet for the Edge engine; Piper/Kokoro work offline. The UI runtime is
Python 3.14.11 (embedded in the portable ZIP); the separate Silero offline
runtime uses Python 3.12.16.

## About the name

**Lindóma** is an Elvish-inspired name, pronounced *LIND-oh-mah* with the
stress on the second syllable. It is the project's name; no specific Elvish
translation is claimed.

## Desktop interface

The desktop uses PyQt6 with Windows 11 / WinUI 3-inspired light and dark Fluent themes,
not a native WinUI framework port. Appearance settings offer five accent palettes and
are saved per profile. See the [GUI controls and validation matrix](docs/gui-controls.md).

The new desktop candidate adds a [manual test chat](docs/test-chat.md), explicit
−/+ speed controls and [custom sources and local Piper imports](docs/community-voices.md).
No platform connection is needed to audition installed voices in the test chat.
Local compatible Kokoro packs and the pinned official Silero RU model are also supported;
see [model import formats and safety limitations](docs/multi-engine-import.md).
[Interface language](docs/interface-language.md) follows the system by default,
with a Russian/English override in Settings (applied on next launch).
The features are in this candidate, not the previously published release.

## Features (proven)

Every claim below is backed by a slice script or the test suite:

- **Twitch chat → Piper** — local, fully offline speech synthesis
  (`scripts/test_vertical_slice.py`, live-verified).
- **Twitch chat → Edge TTS** — cloud engine with automatic fallback to Piper
  on network errors (`scripts/test_edge_slice.py`, live-verified).
- **YouTube live chat → TTS** — `pytchat` live-chat reader (daemon pump
  thread), covered by the listener unit tests and verified against a real
  live stream.
- **315 Edge voices** — the real `edge_tts.list_voices()` catalog, cached on
  disk at `~/.cache/lindoma/edge_voices.json`.
- **17 curated Piper voices** — ONNX models, auto-downloaded on first use.
- **54 Kokoro voices** — local `kokoro-onnx` engine, in the voice catalog and
  selectable in simple mode.
- **386 original voices** — 315 Edge + 54 Kokoro + 17 Piper; the catalog's
  **Selected** button syncs the simple-mode voice dropdown.
- **Real queue with pause/resume/skip/clear** — the simple-mode queue is live:
  pause holds the worker between messages, skip drops the next message without
  interrupting playback, clear drains the queue. Covered by headless tests.
- **Per-voice volume and speed** — each voice carries its own volume (0–100%)
  and speed (0.5–2.0×), saved to `settings.json` and applied at synthesis and
  playback.
- **Browser Twitch authorization (PKCE)** — the bundled public application ID,
  browser permission prompt and local callback; device-code sign-in remains available.
- **Experimental HTTP API, local only** — desktop mode does not start a
  listener. Use `python -m lindoma.cli --headless` only for local testing.
  Direct loopback, Host and Origin checks do not authenticate a caller; do
  not publish the port, forward it, or put it behind a reverse proxy. See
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

The simple-mode GUI and hardware calibration are wired in and covered by the
test suite. The remaining experimental code (OBS/Stream Deck adapters, the
HTTP API's `/obs/*` wiring, Docker files) is marked experimental in its module
docstring — treat it as work in progress.

## Engines

| Engine   | Type                 | Voices             | Offline |
|----------|----------------------|--------------------|---------|
| Piper    | local (ONNX)         | 17 curated voices  | yes     |
| Kokoro   | local (ONNX)         | 54 voices          | yes     |
| Edge TTS | cloud (Microsoft)    | 315 (live catalog) | no      |
| Silero v5.6 RU | local CPU (optional) | 5 Russian voices | yes, after setup |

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

**Recommended: Sign in with Twitch** from the main window → Connections or Settings → Connections. The release includes the public `Lindoma Auth` application ID; users do not register an application. The system browser opens the official Twitch page; approve read-only chat access, then return to Lindoma. The app verifies the account and saves the token pair and expiry before marking it signed in.

If the browser callback cannot run, select **Sign in with a code**. Developers using their own app can open Advanced, supply their own Public Client ID and register the displayed redirect URI. Never enter a Client Secret, password or pre-made token in the dialog. For command-line setup use `python scripts/setup_twitch.py --flow pkce` (or `--flow device`); the CLI defaults to device flow for compatibility and supports an explicit `--client-id` for development.

On Windows the selected profile is stored in Credential Manager without plaintext fallback; POSIX uses the active profile’s private `.env` (0600). The tokens are never printed. Sign-out removes only the local profile record, not the browser session or Twitch's authorization grant. Environment-provided credentials remain externally managed. CLI replacement still requires confirmation (`--yes` opts in).

See [Twitch PKCE setup and security boundaries](docs/TWITCH-PKCE.md).

**Manual alternative:** supply a complete pair of process environment
variables, `LINDOMA_TWITCH_CLIENT_ID` and `LINDOMA_TWITCH_TOKEN` (user token
with `user:read:chat`). Those credentials override persisted credentials
and are not rewritten or automatically renewed. Do not commit credentials.
On POSIX a user-owned private `.env` is also supported.

**Existing Windows plaintext profile:** sign in again using Connections → Twitch sign-in,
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
│   ├── chat/        # listeners: Twitch (EventSub) + YouTube (pytchat)
│   ├── tts/         # engine adapters: piper_engine.py, edge_engine.py, kokoro_engine.py
│   ├── voices/      # voice model + registry
│   ├── ui/          # PyQt6 GUI — simple mode wired, covered by tests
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
verifies the PyQt6 import before the suite runs). As of the 0.5.3rc1 UX-fixed
candidate: **2260 tests collected; local acceptance run 2200 passed, 48
failed, 12 skipped** — every failure is local machine state (Windows
Credential vault holding real Twitch credentials, a real GPU behind
nvidia-smi), reproducible on the pristine base without the UX patch; the
48-machine-state caveat does not apply to a clean CI runner. The geometry
assertions need `QT_QPA_PLATFORM=windows` + `QT_STYLE_OVERRIDE=Fusion` on a
Windows desktop; headless CI keeps the offscreen QPA plugin. The skips are
network tests, run explicitly with `--run-network`. CI runs the same command
plus a verbose per-test Qt proof (`.github/workflows/ci.yml`).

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

**Privacy.** Message text never lands in the log at `INFO`: chat events record
only `text_length`, not a stable text fingerprint, username or channel. Full text is
written only at `DEBUG` **and** when `logging.log_full_text` is set to `true` in
`settings.json` (off by default). Tokens and `.env` values are never logged.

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

# Run the same zero-baseline correctness gate as CI (no model or audio device needed)
python -m pip install ruff==0.17.8
python scripts/quality.py correctness

# Optional: run the broader project lint configuration
ruff check src/
```

## OBS Audio Setup

Lindoma can send its TTS output to a **specific output device** instead of the
system default, so a streamer can capture the voice in OBS separately from the
game audio. Pick the device in the simple-mode **Output device** dropdown (the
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
3. Select the **Lindoma.exe** process (or the Lindoma window).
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

## Voice previews

Catalog cards can audition the exact installed voice, or a separately labelled
voice demonstration where available. Local model installation is explicit;
auditioning a demonstration does not download the model. The first request
for a remote sample needs internet; bundled or cached samples can be heard
offline. Not every voice has a verified sample. No other voice is substituted.
See [preview provenance and coverage](docs/catalog-demos.md).

The manual test chat supports custom text using installed voices, with an
explicit cloud opt-in for Edge. See [test chat](docs/test-chat.md).

## License

MIT License — see [LICENSE](LICENSE) for details.

## Related

- [edge-tts](https://github.com/rany2/edge-tts) — Microsoft Edge TTS
- [piper](https://github.com/Rhasspy/piper) — fast local TTS
- [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) — local Kokoro TTS
- [twitchio](https://github.com/TwitchIO/TwitchIO) — Twitch bot framework
- [pytchat](https://github.com/taizan-hokuto/pytchat) — YouTube live-chat reader

### Конфиденциальность / Privacy
При запуске каталог Edge читается локально. Обновление у Microsoft при запуске
можно отдельно разрешить в настройках. Автономный режим запрещает новые
внешние подключения чата, облачный синтез, загрузки моделей и сетевых демо.
Установленные локальные голоса доступны без сети. Перезапустите приложение,
чтобы закрыть уже активные соединения. Обычная калибровка не обращается к Google.
Ранее созданные журналы не изменяются; для передачи используйте экспорт диагностики.

Edge catalog refresh at startup is opt-in. Offline mode blocks new chat connections,
cloud speech, catalog/model downloads and online demos. Installed local voices do not
require network access. Restart after changing settings to close existing connections.
Ordinary calibration makes no Google or ping probes. Historic logs are not rewritten;
share a diagnostics export rather than the raw logs.

### Russian voices
Silero v5.6 RU is the primary Russian speech option once installed. Kokoro-RU is a separate optional local adaptation; Piper is the local reserve and Edge is an explicitly selected cloud option. See [Silero voice research and CIS candidates](docs/SILERO-VOICE-RESEARCH.md).

### Optional audio plugins
The RVC-compatible postprocessor is off by default and connects only to a separately configured local service. See [RVC plugin setup and security boundaries](docs/RVC-PLUGIN.md).

### Curated Russian voice sources
Use the voice catalog to select the built-in Silero Team or Kokoro-RU publisher source. See [verified source registry and recordings](docs/CURATED-RU-SOURCES.md).
