# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and the project adheres to
[Semantic Versioning](https://semver.org/).

## [Unreleased]

- The pronunciation dictionary accepts English words for Silero v5.6 RU in Test Chat and on stream (#95).
- Test Chat English pronunciation: separate preview-only aliases and improved CamelCase names (#95).
- Settings search also finds controls by common Russian and English terms, including OAuth, TTL and audio device names.
- Optional local pronunciation of known Latin author names with Silero v5.6 RU (#108).

### Added

- Sandbox CLI can stage a verified portable upgrade in a new folder without overlaying old application files (#98).
- Diagnostics shows bounded session timing percentiles and queue health; first audio write is distinct from audible onset (#96).

- Test Chat can opt in to offline English pronunciation with the selected Silero v5.6 RU voice (#95).
- Optional whole-word matching for mixed-script masks, separators, digits and repeated letters, including a separate strict cross-script option (#92, #104, #105).
- Five pronunciation modes for viewer mentions, with an editable prefix (#111).
- Live chat can announce every author or only a changed author after completed playback (#108).
- Live chat can group exact repeats from distinct viewers while the original still waits (#107).
- Focus mode can admit only genuinely addressed live messages on Twitch or YouTube (#109).
- Settings has five navigable groups, a compact sidebar and search that opens the matching control (#112).

### Fixed

- A waiting group keeps its first place in the queue and expires from its newest message (#107).
- Catch short blocked words written with mixed Latin and Cyrillic lookalikes next to ordinary punctuation when disguise matching is on (#104).
- Fit catalog columns to the visible area and the actual card sizes when window or text sizes change.
- Recognize U+2024 (one dot leader) in links and mail addresses before speech (#160).
- Count only the viewer's text toward the stream limit. Omit the author prefix if the full phrase would exceed 1,000 characters (#108).
- Hide complete email addresses, including international domains and quoted local parts, before speech.
- Settings, including Twitch sign-in and the diagnostics file picker, leave stream controls available (#112).
- Protect pronunciation dictionaries from conflicting edits, recover from rejected Silero phrases and verify local offline kit paths and size limits (#79, #83, #84).
- Replace complete web URLs containing email addresses; preserve the selected mention prefix when announcing authors (#111, #108).
- Avoid rendering an already prepared waiting message again on every incoming chat event (#108).
- Preserve manually set Test Chat volume across voice changes; fit the channel field and settings controls at compact window sizes (#112).
- Keep expanded settings navigation readable when the system font needs a wider sidebar, without overriding manual collapse (#112).
- Use imported voice language metadata for mention prefixes, and support joined emoji and valid dotted handles in mixed Test Chat (#95, #111).
- Report grouped and focus-filtered messages separately and clear rejected speech from instance state (#96, #83).
- Keep viewer and channel identifiers out of generic and nested log metadata (#96).
- Diagnostic reports include the newest 8191 eligible events across rotated logs, the build ID when available and report-local message ordinals (#96).
- Focus mode no longer treats mentions embedded in URLs with fullwidth separators as direct addresses (#109).

## [0.5.5] - 2026-12-29

### Fixed

- Links and mail addresses written with stress marks, invisible characters or wide dots are no
  longer spoken.
- A skipped message whose synthesis fails is counted once and does not bring the session closer to
  a stop.
- With the English interface, the voice filter names Kabardian, Khakas, Udmurt and Kalmyk instead
  of "Default".
- `runtime.log` no longer holds names of viewers, the channel or a hash of the message text.

## [0.5.4] - 2026-12-28

### Changed

- Kokoro 0.7.0 reads English decimals with "point": "three point five".
- The portable ZIP is 92 MB instead of 105 MB.

### Fixed

- YouTube chat connects again, age-restricted streams included.
- A YouTube stream without a chat gets a message of its own, not "wrong ID".
- The application no longer closes after the Twitch sign-in on Windows.
- An internal error is shown and logged, and the application keeps running.
- Links on new domains such as `casino.bond/go` are filtered.
- Removing a message from a full queue no longer drops another one.

## [0.5.3] - 2026-12-27

### Added

- Three Russian Kokoro voices: Sveta, Masha and Dima, offline (265 MiB, OpenRAIL licence).
- Silero v5.6 RU: five offline Russian voices, installed separately. The model is for
  non-commercial use only.
- Silero CIS: 60 offline voices for 20 languages, including Russian, Ukrainian, Kazakh and
  Tatar (MIT licence).
- Silero can be installed without internet from a folder prepared on another computer.
- Own voices: Piper and Kokoro from files, Piper from a Hugging Face repository or from a
  JSON catalog on any https site.
- 27 voices can be played before the installation.
- Twitch sign-in through the browser, without a Client ID. The sign-in with a code and an own
  Client ID remain. The window can check the sign-in and sign out.
- The channel field accepts links to Twitch and YouTube channels and streams.
- Test chat with its own voice, speed, volume, output device and history.
- History of the last 100 messages.
- The queue shows how many messages were skipped and why, and the delay from message to sound.
- Stress dictionary in Settings > Pronunciation, and stress marks in messages ("прив+ет").
- Silero reads numbers, dates, prices and phone numbers in Russian words.
- Word sets against profanity and insults, and an own replacement phrase.
- Experimental: finished speech can pass through an RVC model on a separate local server.
- The interface and the messages of the stream are available in English.
- The mobile panel filters voices by several languages at once.
- `Lindoma.exe` starts the portable build without a console window. It is not signed, so
  Windows may warn on the first start.
- The build commit is shown in Settings > About and by `--version`.
- `THIRD-PARTY-NOTICES.txt` lists the licences of all bundled components.
- Application icon.

### Changed

- The window has the pages Stream, Test chat, History, Library and Catalog, and one
  settings window.
- Skip stops the message that is being spoken.
- The next message is synthesized while the current one plays, so the pause between messages
  is shorter.
- Silero speaks about twice as fast.
- The stream and the test chat have separate length limits, 500 characters by default
  instead of 200.
- A maximum message age of 0 means no limit, and paused time no longer counts.
- Channel, platform, voice and volume are restored on the next launch.
- The Edge voice list is updated only on request.
- Library and catalog show Russian and English voices first; "Recommended" replaces the
  sorting by popularity, which had no data behind it.
- The portable ZIP is about half the size. Own Arabic and Hebrew Piper voices do not work in it.
- A new portable ZIP can be unpacked over the old folder: it no longer contains
  `config/settings.json`.

### Fixed

- Speech no longer crackles while synthesis keeps the CPU busy.
- A slow phrase or a message such as "①" no longer stops the speech of the stream.
- Messages are not lost while Twitch connects or a voice loads.
- No endless reconnects after Twitch rejects or revokes the sign-in.
- YouTube chat no longer stops on some avatars, and the queue is read to the end after the
  broadcast.
- The link filter catches links without `http://`, such as `discord.gg/abc`, but not `node.js`.
- E-mail addresses are filtered like links.
- Blocked words with a stress mark are filtered.
- Chat is not read without filters when the settings file is damaged.
- Closing the library during a preview no longer crashes the application.
- Start is blocked when there is no audio device.
- A saved voice that is unavailable for the moment is no longer replaced.
- A long queue no longer freezes the window.
- Voice files are checked by SHA-256, broken downloads are retried, and the reason of a
  failure is shown.
- `/api/voices` reports favourite voices correctly.
- The filters check the whole message, not only the part that is spoken.
- A failed read of the YouTube chat is not taken for the end of the broadcast.
- Calibration does not contact Google and measures the installed Piper; Edge only on request.
- Skip never affects the message after the one that was shown.
- A stopped phrase does not appear in the history of the test chat.
- Messages removed with Clear are counted among the skipped ones.
- Silero installs from the usual download folder on Windows; a longer path gets a clear message.
- Silero speaks messages whose only Russian letter is "ё".
- Kokoro no longer closes the application when the path of its folder has Cyrillic letters.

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
- `lindoma --version` now reports the real package version (`0.1.0`) instead of
  a hardcoded portable string.