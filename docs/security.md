# Security boundaries

## HTTP API and mobile panel

Experimental. They start only with `--headless`, on the loopback address, and have no user
authentication. Do not forward the port, publish it or put it behind a reverse proxy. The
panel is at `http://127.0.0.1:8080/mobile/panel` and controls the queue of the API, not of the
window.

## OBS

Capturing the sound of Lindoma needs no control connection. The control adapter is
experimental, connects only to the local OBS and sends no password. Do not turn the OBS
authentication off to use it.

## Voices

- Downloads are limited to the listed hosts and checked by size and SHA-256.
- A Silero model can execute code when it is loaded, so only the pinned files are opened.
- An own voice is not checked by anyone: add only voices whose author you trust.

## Twitch sign-in and logs

- Windows keeps the tokens in the Credential Manager, POSIX in a private file.
- For a bug report send the export of **Settings > Diagnostics**, not the raw log. It has no
  message text, names, exact times or hashes. The same from the console:
  `python -m lindoma.core.diagnostics runtime.log support.jsonl`.
  It keeps the newest 8191 eligible events from the current log and up to five consecutive
  backups, oldest first. It reads at most 10 MiB from each regular file, stopping at a gap
  or a clipped tail. Regular logs can have hard links; symbolic links and special files are
  not read. Export during rotation is not an atomic snapshot.
