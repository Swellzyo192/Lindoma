# Lindoma

English | [Русский](README.ru.md)

**Multi-engine TTS chat reader for streamers**

Reads Twitch or YouTube live chat and speaks the messages: offline with Piper, Kokoro
or Silero, or in the cloud with Edge TTS. If Edge fails during a stream, Lindoma can use
the local Piper voice Irina when it is available.

**Озвучка чата Twitch и YouTube для стримеров.** Lindoma читает сообщения зрителей вслух с помощью локальных голосов Piper, Kokoro и Silero или облачного Edge TTS. Портативная версия для Windows 10/11 x64 не требует установки Python. [Полное описание на русском](README.ru.md).

![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![License](https://img.shields.io/badge/License-MIT-green)
![CI](https://github.com/Swellzyo192/Lindoma/actions/workflows/ci.yml/badge.svg)
![Release](https://img.shields.io/github/v/release/Swellzyo192/Lindoma?label=release)

## Download

The portable build for Windows 10/11 x64 needs no installation and brings its own Python:
[all releases](https://github.com/Swellzyo192/Lindoma/releases). Each release page lists the
changes and the SHA-256 of the archive. Unpack it and start `Lindoma.exe`; updating and the
Windows warning about an unsigned program are described in [PORTABLE.md](PORTABLE.md).
The features below describe the current source; see the notes for changes in a particular release.

## About the name

**Lindóma** is an Elvish-inspired name, pronounced *lin-DOH-mah* with the
stress on the second syllable. It is the project's name; no specific Elvish
translation is claimed.

## Features

- **Twitch and YouTube live chat**: paste a channel name or a link.
- **Twitch sign-in** through the browser, without registering an application.
- **454 voices** in six engines, see [Engines](#engines), and
  [own Piper and Kokoro voices](docs/own-voices.md).
- **Queue** with pause, skip and clear. Skip stops the message that is being spoken.
- **Optional global Windows shortcuts** for skip and pause/resume in Settings > Audio. Both are
  unassigned by default. Windows reserves registered combinations while Lindoma runs.
  Use the [manual release checklist](docs/release-checklist.md) for in-game testing.
- **Filters**: links and e-mail addresses, a pause between the messages of one user, blocked words,
  length and age of a message.
- **Test chat** to try a voice without a stream, and a history of the last 100 fully played messages.
- **Volume and speed** of each voice, a separate output device for OBS.
- **Stress dictionary** for the Russian voices of Piper, Kokoro RU and Silero.
- **Interface** in Russian and English, light and dark, with five accent colours.
- **Experimental: voice effect** through an RVC model on a separate local server. Off by default;
  Lindoma does not install or start the server. If conversion fails, the original speech plays.
- **Experimental: HTTP API and mobile panel**, local only. The desktop mode does not start a
  listener; use `python -m lindoma.cli --headless` for local testing. The panel controls only
  the API queue, not the desktop queue. Loopback, Host and Origin checks do not authenticate
  a caller: do not publish or forward the port or put it behind a reverse proxy. See
  [security boundaries](docs/security.md).

## Not ready yet

- Experimental OBS control and Stream Deck: written, never tried with a live OBS or a real device.
  Ordinary OBS audio capture does not require the control adapter.
- Kick chat and plugins: not available in the application, see
  [specs/product.md](specs/product.md).

## Engines

| Engine | Runs | Voices | Languages | Size | Licence of the voices |
|--------|------|--------|-----------|------|-----------------------|
| Piper | offline | 17 | several | one model per voice | set by each voice |
| Kokoro | offline | 54 | several, no Russian | 337 MiB | Apache-2.0 |
| Kokoro RU | offline | 3 | Russian | 265 MiB | OpenRAIL |
| Silero v5.6 RU | offline | 5 | Russian | separate CPU runtime | CC BY-NC-SA 4.0, **non-commercial** |
| Silero CIS | offline | 60 | 20, including Russian | 124 MiB and the runtime | MIT |
| Edge TTS | Microsoft cloud | 315 | many | no download | service of Microsoft |

Offline voices need their model files installed first, usually by downloading them from the
**Catalog**. Silero uses a CPU-only runtime; CUDA is not available. Silero also supports
installing from a folder prepared on another computer.
Installation, licences and use without internet for Silero: [docs/silero.md](docs/silero.md).

## Installation from source

Python 3.11 or newer. Windows 10/11; Linux is supported partially.

```bash
git clone https://github.com/Swellzyo192/Lindoma.git
cd Lindoma
pip install -e .
lindoma
```

## Twitch sign-in

Press **Sign in to Twitch** («Войти в Twitch») and approve the access in the browser. If the
browser cannot return to Lindoma, use the sign-in with a code. An own Client ID of a **Public**
application from <https://dev.twitch.tv/console/apps> is accepted too.

- From the console: `python scripts/setup_twitch.py`.
- Windows keeps the tokens in the Credential Manager of the user, POSIX in the private `.env`
  of the profile (mode 0600). Lindoma renews them and never prints them.
- A portable folder does not carry the sign-in to another user, computer or path.
- `LINDOMA_TWITCH_CLIENT_ID` and `LINDOMA_TWITCH_TOKEN` (scope `user:read:chat`) override the
  saved sign-in and are not renewed.
- To import an old plaintext file:
  `python -m lindoma.core.setup_twitch --migrate-legacy PATH_TO_OLD_ENV`. The old file stays:
  delete it afterwards, and revoke the access in Twitch if it was shared.

## Voice in OBS as a separate source

Choose the **Output device** on the Stream page. If the device disappears, Lindoma uses the
system default and says so.

- **Application Audio Capture** (OBS 28+): keep the default device, add the source and select
  the **pythonw.exe** process of the Lindoma window: `Lindoma.exe` only starts it.
- **Virtual cable**: install [VB-Cable](https://vb-audio.com/Cable/), choose *CABLE Input* in
  Lindoma and add **Audio Input Capture** with *CABLE Output* in OBS. To hear the voice
  yourself, set **Audio Monitoring** of that source to *Monitor and Output*.

## Logs

`runtime.log` holds one JSON object per event, 10 MB and five older files at most:

| Mode | Folder |
| --- | --- |
| installed | `.config/lindoma/logs` in the home folder of the user |
| portable | `logs` in the folder of Lindoma |

- The log records message lengths rather than full text by default and does not record
  viewer names, channel identifiers or tokens as fields. Full text is written only at the
  level `DEBUG` with `logging.log_full_text` set to `true` in `settings.json`.
- For a bug report, use the diagnostics export rather than the raw log; see
  [security boundaries](docs/security.md).
- `LINDOMA_LOG_LEVEL` sets the level: `DEBUG`, `INFO` (default), `WARNING` or `ERROR`.
- `python scripts/analyze_logs.py <file or folder> [--json]` reports delays, errors,
  reconnects and memory.

## Development

Setup, checks and release steps: [AGENTS.md](AGENTS.md). What it must do and why: [specs/](specs/README.md).

```bash
QT_QPA_PLATFORM=offscreen pytest tests/ -q -rs
```

## License

MIT, see [LICENSE](LICENSE). The portable ZIP also contains GPL components, listed in its
`THIRD-PARTY-NOTICES.txt`.

## Related

- [edge-tts](https://github.com/rany2/edge-tts) — Microsoft Edge TTS
- [piper](https://github.com/OHF-voice/piper1-gpl) — fast local TTS
- [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) — local Kokoro TTS
- [twitchio](https://github.com/TwitchIO/TwitchIO) — Twitch bot framework
