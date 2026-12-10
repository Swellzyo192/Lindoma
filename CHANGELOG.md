# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and the project adheres to
[Semantic Versioning](https://semver.org/).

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