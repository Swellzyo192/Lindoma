# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and the project adheres to
[Semantic Versioning](https://semver.org/).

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