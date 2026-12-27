# Lindoma

**Read Twitch or YouTube live chat aloud, or try a voice without connecting to a stream.**
Silero v5.6 is the primary local option for Russian. Kokoro, Kokoro-RU and Piper can
also run locally with installed models. Edge TTS sends text to Microsoft over the network.

![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![License](https://img.shields.io/badge/Lindoma_source-MIT-green)
![CI](https://github.com/Swellzyo192/Lindoma/actions/workflows/ci.yml/badge.svg)
![Release](https://img.shields.io/github/v/release/Swellzyo192/Lindoma?label=release)

<a id="download"></a>

## Download and start on Windows

- **Stable:** [v0.5.0](https://github.com/Swellzyo192/Lindoma/releases/tag/v0.5.0).
- **Pre-release with the desktop EXE:** [v0.5.3rc1 UX-fixed](https://github.com/Swellzyo192/Lindoma/releases/tag/v0.5.3rc1), build `56cc09f396c7`. Choose **one** portable ZIP from that release:

  | v0.5.3rc1 asset | Choose it if… |
  | --- | --- |
  | [`Lindoma-Portable-Silero-v56-UX-fixed-x64.zip`](https://github.com/Swellzyo192/Lindoma/releases/download/v0.5.3rc1/Lindoma-Portable-Silero-v56-UX-fixed-x64.zip) | You want all five Silero v5.6 RU voices without a model download. Includes the CPU model and its separate Python runtime components. |
  | [`Lindoma-Portable-UX-fixed-x64.zip`](https://github.com/Swellzyo192/Lindoma/releases/download/v0.5.3rc1/Lindoma-Portable-UX-fixed-x64.zip) | You want the smaller base app and will choose and install local models yourself, or use Edge online. |

1. On Windows 10/11 x64, compare the ZIP's SHA-256 with its entry in [SHA256SUMS.json](https://github.com/Swellzyo192/Lindoma/releases/download/v0.5.3rc1/SHA256SUMS.json). For the Silero ZIP, run `Get-FileHash .\Lindoma-Portable-Silero-v56-UX-fixed-x64.zip -Algorithm SHA256` in PowerShell.
2. Extract the **whole ZIP into a new folder** and open **Lindoma.exe** there. It launches the embedded Python; it is not a standalone executable. No system Python or pip installation is required. If the GUI fails to start, run `.\lindoma.bat --check-deps` from that folder.
3. For the Silero ZIP, open **Catalog → Silero v5.6 RU**, review the model license and, if you accept it, select **Activate offline**. First activation verifies and installs the included components locally; seeing a voice in the catalog is not the same as having it ready for speech. In the base ZIP, use **Catalog** to install a local voice first. See the [offline kit guide](docs/SILERO-OFFLINE-KIT.md).
4. Open **Test chat**, pick the installed voice, type a short phrase and select **Speak**. No platform account or live chat is needed.

**Release vs. source:** These downloads are snapshots, not builds of the current
`main` branch. In particular, the published v0.5.3rc1 Test chat does **not** apply the
live word filter. Use a build containing [the Test chat fix](https://github.com/Swellzyo192/Lindoma/pull/25)
to test moderation. [Profile validation and legacy rule limits](https://github.com/Swellzyo192/Lindoma/pull/30)
landed later as well. See the [changes since the pre-release](https://github.com/Swellzyo192/Lindoma/compare/v0.5.3rc1...main).

**Portable updates:** New builds from this source omit `config/settings.json`.
Older ZIPs can overwrite that file. Back it up before updating. For a clean upgrade,
extract the ZIP to a new folder, then copy your settings into its `config` folder.
A different portable path can require signing in to Twitch again.

## Using the desktop

- **Stream speech:** choose Twitch or YouTube, enter the channel or live video, select a ready voice and press **Start**. Live chat needs internet even when synthesis runs locally. For Twitch, sign in once for the active profile (see below).
- **Queue:** Pause holds the next utterance. **Skip interrupts the current utterance**; it does not skip the next message when nothing is playing. Clear removes waiting messages. **Spoken history** keeps the last 100 fully played stream messages in memory, not on disk.
- **Chat filters:** in **Settings → Chat filters**, choose optional Twitch/YouTube presets or add personal words. Select whether to skip the whole message or speak your replacement phrase, then **Save filters**. These are local speech rules, not official platform ban lists. The link policy also suppresses recognizable email addresses and `mailto:` spans as a whole; in replacement mode the neutral link label is spoken instead. It does not resolve addresses or recursively decode obfuscated text. On current `main`, Test chat uses the saved personal rules and all enabled platform presets; live chat uses its own platform's presets on the next session. Live and Test chat length limits are independent (500 characters each by default).
- **Voice library and Catalog:** pick a voice or install its package. An installed voice can read your own text; a labeled demo, where available, is a recording and does not install a model. A remote demo needs internet on first use. See [voice previews](docs/catalog-demos.md), [custom catalog sources](docs/community-voices.md) and [local import formats](docs/multi-engine-import.md).
- **Settings:** Russian/English follows the system by default, with a manual override; restart after changing language. The light/dark themes and five accent colors are implemented in PyQt6, not native WinUI. See [interface language](docs/interface-language.md) and [GUI controls](docs/gui-controls.md).

## Voice engines

The bundled index contains **423 catalog entries**, not 423 installed voices.
Catalog refreshes and custom imports can change what you see.

| Engine / pack | Bundled entries | Where it runs |
| --- | ---: | --- |
| Silero v5.6 RU | 5 | Local. Aidar, Baya, Kseniya, Xenia and Eugene share one model. Offline activation is available in the Silero ZIP. |
| Silero CIS Base (RU) | 29 | Separate optional local pack, not bundled with the v5.6 weights. |
| Kokoro / Kokoro-RU | 54 + 3 | Local after setup. Sveta, Masha and Dima use the separate [Kokoro-RU adaptation](docs/KOKORO-RU.md), not the stock multilingual model. |
| Piper | 17 | Local ONNX models; the local reserve for speech. |
| Edge TTS | 315 | Cloud. These are entries in Lindoma's bundled snapshot, not a guarantee of current Microsoft availability. |

Local engine failures do not silently send chat text to Edge. For live speech
explicitly using Edge, certain network errors or timeouts can fall back to Piper
if its voice and dependencies are available. Some Latin-only chat tokens can
be rejected by Russian Silero; if a line is skipped, check the diagnostics
before attributing it to the model. See [Silero setup and license](docs/silero.md) and
[curated Russian voice sources](docs/CURATED-RU-SOURCES.md).

<a id="twitch-credentials-chat-slice"></a>

## Twitch sign-in and existing profiles

Lindoma reads Twitch chat using EventSub and TwitchIO 3.x. This listener
requires a user access token with the `user:read:chat` scope; it does not read anonymously.

Open **Settings → Connections → Sign in with Twitch**. The release includes the public `Lindoma Auth` application ID; users do not register an application. The system browser opens the official Twitch page; approve read-only chat access, then return to Lindoma. The app verifies the account and saves the token pair and expiry before marking it signed in.

If the browser callback cannot run, select **Sign in with a code**. Developers using their own app can open Advanced, supply their own Public Client ID and register the displayed redirect URI. Never enter a Client Secret, password or pre-made token in the dialog. For command-line setup use `python scripts/setup_twitch.py --flow pkce` (or `--flow device`); the CLI defaults to device flow for compatibility and supports an explicit `--client-id` for development.

On Windows the selected profile is stored in Credential Manager without plaintext fallback; POSIX uses the active profile’s private `.env` (0600). Do not share tokens or raw profile files. Sign-out removes only the local profile record, not the browser session or Twitch's authorization grant. Environment-provided credentials remain externally managed. CLI replacement still requires confirmation (`--yes` opts in).

See [Twitch PKCE setup and security boundaries](docs/TWITCH-PKCE.md).

**Manual alternative:** supply a complete pair of process environment
variables, `LINDOMA_TWITCH_CLIENT_ID` and `LINDOMA_TWITCH_TOKEN` (user token
with `user:read:chat`). Those credentials override persisted credentials
and are not rewritten or automatically renewed. Do not commit credentials.
On POSIX a user-owned private `.env` is also supported.

**Existing Windows plaintext profile:** sign in again from **Settings → Connections**,
or explicitly import the previous local file with
`python -m lindoma.core.setup_twitch --migrate-legacy PATH_TO_OLD_ENV`.
For a portable profile launch `setup_twitch.bat --migrate-legacy PATH_TO_OLD_ENV`
from that bundle. The command leaves the old file untouched; after confirming
the new sign-in, remove or secure the old copy yourself. If it was shared,
revoke it in Twitch and authorize again. A portable Windows folder does not
carry Twitch credentials to another user, machine, or folder; configure Twitch
there rather than copying the old plaintext file.

## Optional integrations

- **RVC-compatible voice conversion** is an optional postprocessor, not a text-to-speech engine. It is off by default and requires a separately configured local service and voices. See [RVC setup](docs/RVC-PLUGIN.md).
- **OBS/Stream Deck control** is experimental. Do not disable OBS authentication to use the legacy adapter. Audio capture in OBS does not need the control adapter; see [OBS audio setup](#obs-audio-setup) and [control limitations](docs/obs-security.md). Do not rely on unverified hardware actions or use Kick as a supported live source.
- **Experimental HTTP API**: desktop mode does not start a listener. Use `python -m lindoma.cli --headless` for local testing only. The API is not the desktop queue. Loopback, Host and Origin checks do not authenticate callers; do not publish or forward the port. See [security boundaries](docs/security-hardening.md) and [Docker](docs/docker.md).

<a id="installation"></a>

## Running from source

The project specifies Python 3.11+; the Linux CI test environment uses Python
3.12. This is separate from the Windows portable runtime (CPython 3.14.11)
and the v5.6 offline CPU kit (CPython 3.12.16).

```bash
git clone https://github.com/Swellzyo192/Lindoma.git
cd Lindoma
python -m venv .venv
# Activate: source .venv/bin/activate (bash) or .\.venv\Scripts\Activate.ps1 (PowerShell)
python -m pip install -e ".[dev]"
python -m lindoma.cli --version
python -m lindoma.cli --gui
```

### Tests

For headless Linux tests, install the Qt/PortAudio system libraries and test
dependencies listed in the [CI workflow](.github/workflows/ci.yml).
Run these in the activated environment:

```bash
python -m pip install httpx2
QT_QPA_PLATFORM=offscreen python -m pytest tests/ -q -rs
```

The [Piper/audio slice](scripts/test_vertical_slice.py), [Twitch slice](scripts/test_twitch_slice.py) and [Edge slice](scripts/test_edge_slice.py) exercise real hardware or network services; they are not prerequisites for the offline GUI tests.

To run the same narrow, zero-baseline Python correctness check as CI:

```bash
python -m pip install ruff==0.17.8
python scripts/quality.py correctness
```

[CI](https://github.com/Swellzyo192/Lindoma/actions/workflows/ci.yml) covers
the Linux suite, installed wheel, Docker health and Windows portable launcher
smoke tests. Passing them does not verify audible output, a live account,
or every USB/OBS configuration. See the [release acceptance checklist](docs/security-hardening.md).

## Logs and diagnostics

For a bug report, use **Settings → Diagnostics** to export a diagnostic file
instead of sharing the raw log or your profile. The structured log rotates at
10 MiB and retains up to five backups. Locations:

| Mode | Runtime log |
| --- | --- |
| Portable | `<extracted folder>/logs/runtime.log` |
| Normal profile | `~/.config/lindoma/logs/runtime.log` (`~` is the user's home, including on Windows) |

To inspect queue age, synthesis/playback timings and drop reasons locally:

```bash
python scripts/analyze_logs.py ./bundle/logs --json
```

The default per-user cooldown is 5 seconds and the live queue freshness limit
is 20 seconds (`filters.max_message_age_s`, zero disables expiry). These
settings can explain messages that never reach speech during a burst.

**Privacy:** Edge catalog refresh on startup is opt-in. Offline mode blocks
new chat connections, cloud speech, model downloads and remote demos;
installed local voices can still read Test chat. Restart after changing
network settings to close existing connections. Chat text is not logged at
the default level; debug logs can contain more data if full-text logging is
explicitly enabled. Existing logs are not rewritten.

## OBS Audio Setup

Lindoma can send its TTS output to a **specific output device** instead of the
system default, so a streamer can capture the voice in OBS separately from the
game audio. Pick the device in the simple-mode **Output device** dropdown (the
first entry, *System default*, keeps the OS default). The selection is saved in the active profile and re-applied at startup; if the saved device
disappears, Lindoma falls back to the default and warns in the status line. The
same device is used for voice-preview playback.

These are audio-routing options, independent of the experimental OBS control adapter. Verify the selected source on the OBS meter before going live.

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
3. Select the running **Lindoma window**. The portable EXE is a launcher; audio comes from the bundled Python process, not the launcher itself.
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

With any of these routes, the game audio stays on the default/desktop path and the TTS voice
is a separate OBS source you can mix, duck, or mute independently.

## About the name

**Lindóma** is an Elvish-inspired project name, pronounced *lin-DOH-mah*.
No specific Elvish translation is claimed.

## License

Lindoma's own source is under the [MIT License](LICENSE). The portable ZIP
also contains third-party software with separate terms, including PyQt6 and
Piper. Voice model licenses are separate: Silero v5.6 RU weights use
**CC BY-NC-SA 4.0**, and Kokoro-RU weights use **OpenRAIL**. Read the
[third-party notices](THIRD-PARTY-NOTICES.md) and the model terms before
using a voice on a monetized stream or redistributing it.

## Related

- [Silero models](https://github.com/snakers4/silero-models) — local Russian speech
- [edge-tts](https://github.com/rany2/edge-tts) — Microsoft Edge TTS
- [Piper](https://github.com/OHF-Voice/piper1-gpl) — local ONNX speech
- [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) — local Kokoro TTS
- [TwitchIO](https://github.com/TwitchIO/TwitchIO) — Twitch EventSub client
- [pytchat](https://github.com/taizan-hokuto/pytchat) — YouTube live-chat reader

### Experimental Russian-accented English (Test Chat)

In the sandbox, the five Silero v5.6 RU voices can optionally pronounce English
words locally with a Russian accent. Enable **English with a Russian accent
(test)** in Test Chat. It is off by default and does not affect stream speech,
other voices, or cloud consent. The bundled pronunciation dictionary does not
require a download. Unknown short ASCII names are spelled; long or unsupported
words use a neutral placeholder. Addresses remain subject to the link/email
filter; residual suspicious addresses and over-limit phrases are refused.
This is not translation or native bilingual synthesis. Listening, live
integration and editable pronunciation aliases are future acceptance work.
