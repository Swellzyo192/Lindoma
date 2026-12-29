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

The sandbox supports the bounded multi-file diagnostic report in Settings > Diagnostics and
`python -m lindoma.core.diagnostics runtime.log support.jsonl --report`. The report retains the
newest 8191 eligible events across the current log and fixed-name backups, with one header.
If a file is too large, the report uses its tail and newer files, without splicing earlier history.
Links, non-regular files, incomplete or oversized records are not included. It may be marked
partial when logs change during export. Report-local ordinals and elapsed time are not original
message IDs or physical acoustic measurements.
