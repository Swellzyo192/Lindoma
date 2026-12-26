# Security hardening and release checklist

The desktop application is the default mode. Use the checklist below to record
what was actually verified for a particular release candidate.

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

Identify the **exact candidate**: record the commit, build ID, ZIP variant and
SHA-256. A successful PR run does not verify a later hand-packed archive.
Record which checks passed, failed, were blocked or were waived, and why.

### Automated evidence

- Check the [CI workflow](../.github/workflows/ci.yml) and
  [secret scan](../.github/workflows/secrets.yml) results for the candidate:
  tests, installed wheel, pinned dependency audit, container health, and
  native Windows launcher checks for the Full and Compact CI builds.
- For each ZIP being published, verify its digest and run the applicable
  release gate against that ZIP. See the [portable build instructions](../PORTABLE.md).
  Record separately whether the optional Silero Offline bundle was exercised.

### Manual acceptance

| Area | Check on the identified candidate |
| --- | --- |
| Local speech | Use Test Chat and a real audio output. Try short Russian text and numbers. For the Silero Offline ZIP, activate its bundled pack without network access and try all five voices. For Piper and Kokoro, verify a supported model can be installed from its approved source and can speak. A filled buffer or generated WAV does not prove audible output. |
| Twitch and YouTube | Use a test account or controlled channel. Check Twitch browser sign-in, account status, native credential storage and renewal; verify incoming messages on each claimed platform. Keep tokens, account details and chat text out of the report. |
| Speech filtering | In Test Chat, add a harmless marker to the personal list. Verify both skip and custom replacement; no original marker may enter spoken history. Do not send prohibited terms into a live chat for testing. |
| Concurrent settings | With a disposable profile, save different settings from two running copies. Reopen both and verify both changes were preserved and the file is readable. |
| Accessibility | Exercise the main actions with keyboard and Windows Narrator. At 125%, 150% and 200% Windows display scaling, check control labels, focus, clipping and access to Save/Close. |
| Optional integrations | Verify only the OBS and Stream Deck functions claimed for the release, with the actual software or hardware available. Do not weaken OBS authentication to make a test pass. |

For the 0.5.3rc1 acceptance record, **W02** (clean Windows image / standard
user) was waived, **not passed**. Manual **Stop** was accepted for that
candidate; this is not a measured stop time on every device or later build.
Do not repeat either check as a release blocker solely because this checklist
exists. Distinguish previous evidence from a new test after relevant changes.

Keep LAN support out of scope until authentication, permissions, a protected
transport and independent verification are in place.
