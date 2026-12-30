# Lindoma: portable edition

English | [Русский (на GitHub)](https://github.com/Swellzyo192/Lindoma/blob/main/PORTABLE.ru.md)

Both language versions of this guide are available in the repository. The portable ZIP contains
this English `PORTABLE.md`. This guide describes the current source; see the notes for changes
in a particular release.

Windows 10/11 x64. Python and the dependencies are bundled; no installation is needed.
Extract the archive and start `Lindoma.exe`.

Archives and their SHA-256 checksums: [Lindoma releases](https://github.com/Swellzyo192/Lindoma/releases).

If Windows reports a missing DLL, install the
[Visual C++ Redistributable x64](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist).

Do not extract into `Temp`: Windows deletes files from there. Silero needs a short path,
for example `C:\Lindoma`.

### Windows warning on first launch

`Lindoma.exe` is unsigned, so SmartScreen may show "Windows protected your PC". Download the
archive from the project's release page and verify its SHA-256 against the listed checksum.
Only after checking, select **More info** → **Run anyway**. If EXE startup is blocked,
use `lindoma.bat`.

## Updating

Close Lindoma and back up the `config` and `cache` folders. Extract the new archive over the
old folder, replacing files. Settings and voices remain in place: the current archive contains
neither `config/settings.json` nor the user cache. Twitch sign-in also remains when updating in
the same folder as the same user. Archives for 0.5.1 and earlier contain `config/settings.json`,
so keep a copy of that file before rolling back to those versions.

## Voices

1. Open the **Catalog** page.
2. Select **Download** on a Piper voice card or **Install…** on a card for another engine.
   Kokoro, Kokoro RU, Silero RU and Silero CIS are installed as packages: one download
   makes all the voices of the package available.
3. Select a voice on the **Stream** page.

Installing offline voices usually needs internet access. Once installed, they work without it.
Edge voices are not downloaded and need an internet connection to speak.
The **Your voices…** button adds a voice from your own files. Silero uses a separately installed
CPU runtime; CUDA is not available. See the [Silero guide](docs/silero.md) (in Russian) for
installation, model licences and use without internet.

## Windows global shortcuts

In **Settings > Audio**, assign shortcuts for skipping the current message and for pause/resume.
Both are unassigned by default. Windows reserves registered combinations while Lindoma runs.
Choose unused combinations; clear the assignments to release them. Test the shortcuts with your
game in the foreground before relying on them.

## Experimental integrations

- **RVC voice effect:** off by default. Requires a separate local server and a model that you
  install yourself; Lindoma does not bundle, download or start RVC. If conversion fails, the
  original speech plays.
- **HTTP API and mobile panel:** only with explicit `--headless`, on this computer's loopback
  address. The panel controls the API queue, not the desktop queue. There is no user
  authentication: do not publish or forward the port or put it behind a reverse proxy.
- **OBS control and Stream Deck:** not verified with real OBS or hardware. Ordinary OBS audio
  capture does not need the experimental control adapter.

## Where files are stored

| What | Where |
|------|-------|
| Settings | `config/settings.json` |
| Voices, including your own | `cache/` |
| Log | `logs/runtime.log` |
| Twitch sign-in | Windows Credential Manager |

- **Backup:** the `config` and `cache` folders.
- **Moving:** copy the Lindoma folder. Twitch sign-in is tied to the computer, user and path;
  sign in again at the new location.
- **Removing:** select **Sign out** in **Settings → Connections** and delete the folder.

## If the program does not start

`lindoma.bat` starts it with a console showing the error. `lindoma.bat --check-deps` checks the
bundled dependencies, and `lindoma.bat --version` shows the version and build commit.

## Licences

Lindoma code is under the MIT licence: see [LICENSE](LICENSE). The ZIP also includes GPL
components; all licences and source information are listed in `THIRD-PARTY-NOTICES.txt`.
