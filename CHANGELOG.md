# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and the project adheres to
[Semantic Versioning](https://semver.org/).

## [0.5.2a] - 2026-12-23 (test candidate)

- Expand Russian Silero numbers to words locally before synthesis: integers,
  fractions, percentages, dates, and digit sequences with leading zeroes.
- Recheck expanded live-chat speech against the configured word filters.
- Add independent live-chat and test-chat character limits: both default to 500,
  with a configurable range of 1–1000 in Settings → Chat filters.
- Check the complete live message before limiting its spoken prefix; preserve
  long test-chat drafts and show a character counter.
- Add a numbers-only silent Silero self-check and bounded expansion diagnostics.
- Keep previous queue, audio routing, and privacy behavior.

## [0.5.2] - 2026-12-22 (test candidate)

- Classify Silero text, model, PCM, protocol and cancellation failures.
- Bound local text recovery without changing voice, speed or moderation.
- Add an explicit silent Silero self-check in Diagnostics.
- Preserve CurrentSkip queue behavior and spoken history.

## [0.5.1] - 2026-12-22 (test candidates)

- Shared warmed Silero, bounded speech prefetch, per-message recovery.
- Current-utterance Skip, bounded received-message accounting, spoken history.

## [Unreleased]

- Integrated the 0.5.2a test-candidate line: local Russian number expansion,
  independent live/test chat limits, Silero self-check and bounded recovery.
- Version line moves to 0.5.3a1.

- The next message is synthesized while the current one plays, so the
  pause between queued messages is shorter.
- The portable ZIP is about half the size: unused parts of Qt and Piper are
  gone. Custom Arabic and Hebrew Piper voices do not work in it.
- Optional Russian Silero v5.6 engine: five local voices, CPU only. Piper stays
  the default.
- Application icon.
- One preview volume and one audio player for the whole application.
- Start is blocked when there is no audio device.
- Pause no longer discards the messages it holds: paused time does not count
  towards `max_message_age_s`.
- Channel, platform, voice and master volume are restored on the next launch
  (`session` in `settings.json`). A saved voice that is not available yet is
  kept and selected as soon as it appears.
- The link filter also catches links without `http://` or `www.`
  (`discord.gg/abc`, `example.com`), but not `node.js/React` or `main.py/main.js`.
- Speech no longer crackles when synthesis keeps the CPU busy: the playback
  buffer grew from about 35 to 200 ms.
- The queue panel updates only the messages that changed, so a long queue no
  longer freezes the window for a moment on every change.
- Language filters and voice cards show Russian names, Russian and English come
  first, and the list no longer covers the whole screen.
- The voice library sorts by "Recommended" (Russian, English, then the rest)
  instead of "Popularity", which had no data behind it.
- The voice library shrinks back in a narrow window instead of scrolling
  sideways.
- Tests: fixed outdated expectations and a module leak that broke later tests.
- `/api/voices` reports favourite voices correctly (`is_favorite` was always
  false) and no longer rebuilds the voice catalog for every voice.
## [0.5.0] - 2026-12-21

- Twitch refresh token: auto-renewal with rotation (the NEW refresh token is
  persisted), `reauth_required` status on failure, thread-safe single refresh
  (lock + double-check).
- setup_twitch writes three keys (token/refresh/expires_at) via atomic merge.
- Migration: a legacy .env with only the token, once expired, yields
  reauth_required and a clear GUI status (settings button), without crashes.
- NOT ready now, ONLY: model SHA-256, dependency lockfile
  (+ bat-with-spaces by an execution test — in backlog).

## [0.4.3] - 2026-12-21

- .env chain: resolver with a contract (primary/legacy/missing/incomplete,
  no per-key merging), every call goes through the resolver, setup_twitch
  --env-file + atomic merge write.
- GUI statuses by source; migration: the old repo/.env is read as legacy in
  normal mode, setup writes to up.env_file; portable has no legacy.
- NOT ready now, ONLY: Twitch refresh token, model SHA-256, lockfile.

## [0.4.2] - 2026-12-21

- **Fixed portable GUI start**: `TypeError … not 'LindomaPaths'` in
  `app.py:278` — now `LindomaPaths(app_root=self.paths.app_root)`.
- **Fixed packer over-skips**: `PyQt6/Qt6/bin` (116 entries, 155,996,560
  bytes raw) and `opentelemetry/logs` are no longer cut; `cache`/`logs` are
  excluded only at the bundle root; RECORD kept, lines about non-shipped
  `site-packages/bin/*.exe` cleaned.
- **Unified engine cache via `current()`**: catalog and chat reader see the
  same models (`user_paths._CURRENT`, apply — last wins).
- **Gate**: scenario B (catalog↔reader, isolated HOME, zero new profile
  writes) and scenario C (GUI_READY, exit 0 from the unpacked zip);
  gate default = all three scenarios.
- **Reproducibility**: fixed mtime/sorting/compression, BUILD_INFO.json
  with the build commit SHA.
- **NOT ready**: .env chain (slices 1C–1E), Twitch refresh token, model
  SHA-256, dependency lockfile.

## [0.4.1] - 2026-12-20 — withdrawn, never published; see v0.4.2

## [0.4.0] - 2026-12-20

Stabilization release (chapters 1–6): observability, message tracing, queue
policies and a synthesis deadline on top of the v0.3.1 hardening. Minor bump:
new policies + observability, not only fixes.

### Added

- **Runtime logging and diagnostics** (`core/logger.py`,
  `scripts/analyze_logs.py`) — structured JSON Lines log at
  `<paths.log_dir>/runtime.log`, rotating at 10 MB with 5 backups, plus a
  WARNING-only console handler. Paths come from `UserDataPaths`, so portable
  mode keeps logs inside the bundle root. Events cover chat intake,
  synthesis/playback (with timings and failure types), reconnects, voice
  downloads, `system_health` every 60 s and session start/stop. Message text is
  hashed (SHA-256 prefix + length) at INFO and only written verbatim at DEBUG
  with an explicit `logging.log_full_text` opt-in; tokens and `.env` values are
  never logged. `scripts/analyze_logs.py` reports message rate, synthesis and
  playback latency percentiles, error rate by type, reconnect reasons, fallbacks
  and a memory trend with a slope-based leak check (`--json` available). Queue
  age (`age_at_dequeue`) and total latency (`total_latency`) are reported as
  separate p50/p95 buckets.
- **End-to-end `message_id` tracing** — every chat message gets a
  `session_id:monotonic_counter` id at queue time; it is carried through five
  events per chain (`chat_message_received`, `synthesis_started`,
  `synthesis_completed`/`synthesis_failed`, `playback_started`,
  `playback_completed`/`playback_failed`, plus `message_dropped`), so a single
  message can be followed from intake to speaker.
- **Stale-skip policy** (`FilterSettings.max_queue_age_s`, default 20 s) —
  messages older than the deadline are dropped at dequeue instead of being
  synthesized late; drops are counted and visible as `message_dropped` with
  `reason=stale`.
- **Synthesis deadline** (`synthesis_timeout_s` setting, default 10 s) — every
  synthesis call runs under a wall-clock deadline. Edge over the deadline falls
  back to piper; piper/kokoro over the deadline fail with `error_type=Timeout`
  and the message is skipped (worker survives, G4 counter as usual). The tail
  is cut: on a fake slow engine p95/p50 drops from ~1.0 at 500 ms to 1.0 at
  200 ms with the deadline on.
- **Fallback chain carries the actual engine** — `synthesis_completed` and
  playback events report the engine that really produced the audio plus a
  `fallback:true` flag; the fallbacks metric counts recovered messages too,
  not only failures.

### Fixed

- **M2 (YouTube):** the supervisor stops after 3 reconnect attempts with a
  clear status ("stream ended or broken ID") instead of reconnecting
  forever; the fatal disconnect reason from the listener is surfaced.
- **M5 (voice preview):** preview synthesis moved to a QThread — the GUI no
  longer freezes on a slow network; the button disables until the worker
  finishes.
- **Low trio:** `env.py` reads `.env` as `utf-8-sig` (BOM-safe); `voice_id`
  validated by regex and the resolved model path must stay inside the cache
  (`is_within_cache`); Dockerfile CMD verified (`python -m lindoma.core.server`,
  `/api/health` 200).

### Tests

Full suite: **1405 passed, 5 skipped** (was 1209 at v0.3.1).

## [0.3.1] - 2026-12-12

Extended-mode fix batch (G1–G6): UI chat-label hardening, a single source of
truth for user-data paths, hardened voice loading, per-message TTS fallback,
Twitch connect-error classification with mid-stream revocation, and an
Origin/Host allowlist on the HTTP API. No new platforms, no hotkeys, no
sound-alerts, no OBS-live, no plugin system — those stay in the next slices.

### Added

- **UserDataPaths** (`user_paths.py`) — a single source of truth for every
  user-data location (settings, cache, logs, models, voices). The CLI, GUI,
  server, TTS engines and the voice registry all resolve their paths through
  it instead of hard-coding `~/.config/lindoma` / `~/.cache/lindoma`, so the
  portable bundle and `--portable` keep every write inside the bundle.
- **Origin/Host allowlist on the HTTP API** (`core/server.py`) — a middleware
  guard rejects cross-site and DNS-rebinding requests. The Host header is
  always checked (even in `0.0.0.0` mode): only IP literals that are
  loopback/private/local, `localhost`, `testserver`, or an explicitly
  configured name are accepted; any other host gets `403`. On mutating methods
  (POST/PUT/PATCH/DELETE) a present `Origin` must equal the server's own
  scheme+host+port, else `403`. A missing `Origin` (curl, the same-origin
  panel, an OBS browser source) is allowed when the Host is trusted. Covered
  by 50 regression tests (`tests/test_server_guard.py`).

### Changed

- **Chat-bearing UI labels pinned to PlainText and tooltips escaped** (G1) —
  chat text and nicknames can no longer inject rich-text/markup into the
  window, and tooltips escape their content.
- **Voice loading hardened** (G3-lite) — downloads now carry a timeout and a
  Content-Length check, model files are written atomically, and a failed model
  download is deleted and retried instead of leaving a corrupt file behind.
- **Per-message TTS fallback** (G4) — a synthesis failure now falls back per
  message and is counted in a consecutive-failure counter, instead of a sticky
  "engine is down" latch that never recovers.
- **Twitch connect-error classification** (G5) — connect failures are
  classified (auth, network, rate-limit, unknown) and a mid-stream token
  revocation is detected and surfaced instead of silently dropping the
  connection.
- **Portable build** (G2-c) — `lindoma.bat` gained `--gui`, the build cleans
  before assembling, a `.env` guard aborts the build while the secret Twitch
  token file is present, and `scripts/setup_twitch.py` is bundled so the token
  can be set up from the portable root.
- **CLI `--version`** now prints `0.3.1`.
- **Test suite** grew by 50 tests (the HTTP API guard) — **1342 passed,
  4 skipped**.

### Not ready yet

- **Hotkeys, sound-alerts, OBS-live, plugin system, new platforms** — still
  the next extended-mode slices.
- **Kick chat listener** — not implemented; Twitch and YouTube are live.
- **OBS / Stream Deck / HTTP API `/obs`** — unchanged, still experimental and
  exercised against stubs in tests.

## [0.3.0] - 2026-12-10

Extended-mode slice 1: the simple-mode queue is now real, and every voice
carries its own volume and speed. No new platforms, no hotkeys, no
sound-alerts, no OBS-live, no plugin system — those are the next slices.

### Added

- **Real message queue** (`core/runtime.py`) — `SimpleModeController` keeps a
  live pending queue (`PendingMessage` + `_pending`) that the worker drains in
  order. `pause()` / `resume()` hold the worker **between** messages: the
  message just dequeued finishes playing, the next one does not start until
  resume. `skip()` drops the next queued message without interrupting the one
  already playing. `clear()` drains both the pending list and the asyncio
  queue. Drop-oldest on overflow keeps the two structures in sync. None of
  these are no-ops — proven by headless tests with a blocking player.
- **Per-voice volume and speed** (`core/voice_settings.py`) — each voice id can
  carry its own `volume` (0.0–1.0) and `speed` (0.5–2.0), persisted under the
  `voice_settings` key in `~/.config/lindoma/settings.json`. `speed` is passed
  to the engine at synthesis time (only when it differs from the default), and
  the voice volume is multiplied with the master volume at playback. Simple
  mode gained per-voice volume/speed sliders that save on change and reload
  when a different voice is selected.
- **Queue panel bound to the controller** (`ui/queue_panel.py`) —
  `QueuePanel.set_controller(controller)` wires the panel to the live
  controller: a 500 ms timer syncs the pending list and the paused state, and
  the pause/resume/skip/clear buttons call the controller. `MainWindow` binds
  the simple-mode controller to the queue panel when it opens.

### Changed

- **CLI `--version`** now prints `0.3.0` (it reads the package `__version__`).
- **Test suite** grew by 47 tests — queue 10, queue_panel 12, voice_settings
  21, simple_mode 3, voice_catalog 1 — for **1209 passed, 4 skipped**.

### Not ready yet

- **Hotkeys, sound-alerts, OBS-live, plugin system, new platforms** — not in
  this slice; they are the next extended-mode slices.
- **Kick chat listener** — not implemented; Twitch and YouTube are live.
- **OBS / Stream Deck / HTTP API `/obs`** — unchanged, still experimental and
  exercised against stubs in tests.

## [0.2.1] - 2026-12-10

Portable release: the portable zip now ships its own interpreter, so it runs on
a machine with **no system Python installed**. Packaging only — no new
platforms, engines or features.

### Added

- **Bundled embeddable Python 3.14 x64** (`python/`) in the portable build —
  the official `python-3.14.3-embed-amd64.zip` is unpacked into the
  distribution. Its `python314._pth` is rewritten to keep the stdlib zip, add
  `..\src` and `..\vendor\site-packages` to `sys.path`, and enable `import
  site`, so the vendored cp314 wheels import without a system interpreter.
- **`lindoma.bat` launcher** now prefers the bundled `python\python.exe` and
  only falls back to a system Python when the bundle is absent.
- **Bundled Visual C++ runtime DLLs** (`vcruntime140*.dll`, `msvcp140*.dll`,
  `concrt140.dll`, `vccorlib140.dll`) copied into `python/` so PyQt6 /
  onnxruntime / numpy load on machines without the VC redist.

### Changed

- **`build_portable.py`** gained `bundle_embedded_python()`, `clean_build_junk()`
  and `create_zip()` steps. The build now strips `__pycache__`, `*.pyc`,
  `tests/` and the redundant `vendor/*.whl` before zipping, and emits
  `dist/Lindoma-Portable-v<version>.zip` itself.
- **Portable zip no longer ships the downloaded wheels** alongside the
  installed `vendor/site-packages`, and now carries the interpreter.

### Not ready yet

- **Kick chat listener** — not implemented.
- **OBS / Stream Deck / HTTP API `/obs` / Plugin system** — unchanged from
  0.1.0, still experimental / exercised against stubs in tests.

## [0.2.0] - 2026-12-10

Consolidation release: the YouTube live-chat platform, the real in-process
Kokoro engine, and the expanded voice catalog. No platforms beyond YouTube,
no bundle-Python yet.

### Added

- **YouTube live-chat listener** (`chat/listeners.py`, via `pytchat`) — real
  live-chat reading on a daemon pump thread, normalized into `ChatMessage` with
  `platform="youtube"`. Simple mode gained a Twitch/YouTube switch plus a
  video-id/URL field, and the controller builds the matching listener per
  platform (`build_listener`). Verified against a real YouTube live stream:
  3 messages read and voiced, with the log captured.
- **Real Kokoro engine** (`tts/kokoro_engine.py`, via `kokoro-onnx`) — the
  Kokoro-82M model now runs in-process instead of shelling out to an external
  CLI. Its 54 voices are bundled in `voice_index.json`, the engine is
  selectable in simple mode, and it is part of the voice catalog.
- **Voice catalog: 386 voices** — 315 Edge TTS + 54 Kokoro + 17 Piper. The
  catalog's **Selected** button now syncs the simple-mode voice dropdown.

### Changed

- **Voice catalog grew from 332 to 386** voices (Kokoro's 54 added; Edge and
  Piper counts unchanged).
- **`/api/health` and the OpenAPI `version`** now read from `__version__`
  instead of a hardcoded string, so they cannot drift from the release version.
- **CLI `--version`** prints the package `__version__` (now `0.2.0`).

### Fixed

- **Kokoro Spanish voices** now use the `es` language code (voice prefix `e` →
  `es`, espeak `es`) instead of falling back to English; `ef_dora`, `em_alex`
  and `em_santa` are catalogued as `language: es`.
- **Kokoro size constants** `VOICES_BYTES` / `MODEL_BYTES` corrected to the
  actual on-disk sizes.

### Not ready yet

- **Kick chat listener** — not implemented.
- **OBS / Stream Deck / HTTP API `/obs` / Plugin system** — unchanged from
  0.1.0, still experimental / exercised against stubs in tests.

## [0.1.0] - 2026-12-10

First public release. Everything listed under **Added** is wired in and covered
by the test suite (1135 passed, 4 skipped) unless explicitly marked
experimental.

### Added — works in 0.1.0

- **Simple mode GUI.** A one-window PyQt6 flow for picking a voice, typing
  text and hearing it, with live device selection. Wired in and covered by the
  test suite.
- **332-voice catalog.** 17 curated local Piper voices + 315 live Edge TTS
  voices, resolved through a single `VoiceRegistry`. Kokoro is excluded from the
  catalog (see *Not ready yet*).
- **Sound routing to OBS.** Audio output can be routed to a named OBS / virtual
  audio device; device resolution prefers WASAPI and de-duplicates the same
  device appearing under multiple host APIs. Proven end-to-end against a mocked
  OBS connection.
- **Device filters.** Sound Mapper / remap pseudo-devices are filtered out of
  the device list, and playback-device resolution ranks WASAPI above
  DirectSound/MME/WDM-KS.
- **Hardware calibration.** A startup hardware scan profiles CPU / RAM / GPU and
  recommends a performance profile; covered by the test suite.
- **Core HTTP API.** `/api/voices`, `/api/speak`, `/api/queue`, `/api/settings`
  and `/api/stats` on `127.0.0.1:8080` (enabled with `LINDOMA_API=1`), covered
  by tests.
- **Twitch chat listener.** Reads chat and feeds it to the TTS queue.
- **Engines.** Edge TTS (cloud) and Piper (local ONNX) are real and used by the
  catalog and simple mode.
- **Portable build.** `build_portable.py` produces `dist/Lindoma-Portable/` with
  the source and all dependencies vendored, plus a `lindoma.bat` launcher. It
  does **not** bundle a Python interpreter and does **not** build a
  `Lindoma.exe` — see `PORTABLE.md` for the honest run requirements (system
  Python 3.14 x64 required).

### Not ready yet (experimental / not proven)

- **Kokoro engine** — experimental; it shells out to an external `kokoro` CLI,
  has no in-process inference, and is excluded from the voice catalog and simple
  mode.
- **OBS triggers** — the code is real, but only tested against a mocked OBS
  connection; no live OBS run has proven it.
- **Stream Deck integration** — the code is real, but not proven on hardware.
- **HTTP API `/obs/*` and Stream Deck endpoints** — stubbed in tests, not proven
  live.
- **YouTube / Kick chat listeners** — not implemented.
- **Plugin system** — not implemented.

### Notes

- The portable build's `bin/` is empty: the standalone `piper.exe` /
  `kokoro.exe` download URLs return 404, but the `piper-tts` and `kokoro-onnx`
  Python packages are vendored, so local TTS still works through them.
- `lindoma --version` now reports the real package version (`0.1.0`) instead of  a hardcoded portable string.