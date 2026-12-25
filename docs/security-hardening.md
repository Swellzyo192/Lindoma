# Security hardening and release checklist

The defensive measures below apply to every release. The Desktop is the normal mode.

## 1. Restrict attack surface first (S1, S2, S3, S6, S9)

- Start the experimental HTTP API only with explicit `--headless`. Bind
  directly to loopback; do not reverse proxy it, forward its port or expose
  it to other machines. It has no user authentication, including in Docker.
  Docker runs with no published port; the health check runs inside the
  container.
- Keep request size, concurrency, time and queue retention bounded. Queue
  responses contain metadata, not copies of chat text. The experimental
  queue is not the Desktop playback queue.
- Disable HTTP image-path configuration. The optional local Stream Deck
  path only uses validated images from an explicitly trusted folder.
  Status and queue panels render external values as text.
- The legacy OBS adapter is experimental. It does not send an OBS password
  or connect remotely; authenticated OBS control needs a supported
  obs-websocket client and real integration testing. **Do not turn OBS
  authentication off to use Lindoma.**

## 2. Protect credentials and support files (S5, S8)

- Windows setup stores Twitch credentials in Windows Credential Manager.
  Reconfiguration after relocating a portable profile may require setup
  again. See [the Twitch setup section](../README.md#twitch-credentials-chat-slice)
  for explicit import of an existing .env. Import does not delete the old
  file; after checking the new setup, remove the old plaintext copy from
  shared locations yourself. Don't put real credentials in bug reports.
- On POSIX, the fallback file is private to the account; don't copy or
  sync it. Raw errors and nested credential fields do not belong in logs.
- To share support data, export a restricted set of diagnostic metrics
  instead of sending the raw log:

  ```text
  python -m lindoma.core.diagnostics /path/to/runtime.log ./support.jsonl
  ```

  The output omits raw text, chat names, device labels, exact timestamps,
  message hashes, exception bodies and arbitrary fields. Review it before
  sharing. CI scans tracked files for secrets; the baseline contains only
  previously reviewed test fixtures and public integrity digests.

## 3. Verify what ships (S4, S7)

- Use the platform-specific pinned Windows wheels and verify the official
  embedded Python archive before unpacking it. Inspect the generated
  dependency inventory alongside the final ZIP. The lock is for the Windows
  portable build, not a Linux dependency lock.
- Use only verified model sources and keep integrity checks enabled. A
  supported download can fail closed if an upstream artifact or host
  changes; don't work around that by disabling validation.

## Before publishing

CI runs the full tests, the secret and vulnerability scans, both launchers from the
relocated Windows ZIP and the isolated Docker service. Check by hand on Windows
what CI cannot:

- [ ] Sound: a Piper voice downloaded from the catalog, several phrases, Stop.
- [ ] A live Twitch chat: sign-in, Credential Manager, token renewal.
- [ ] A live YouTube chat.
- [ ] Silero with the real model: installation, all five voices, Stop.
- [ ] Kokoro: model download and speech.
- [ ] Two running copies saving settings at the same time.
- [ ] Windows Narrator, keyboard navigation, 125-200% display scale.
- [ ] OBS and Stream Deck on real hardware before calling them supported.

Keep LAN support out of scope until authentication, permissions, a protected
transport and independent verification are in place.
