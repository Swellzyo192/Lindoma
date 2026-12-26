# Package catalog and install responsiveness (0.5.0)

## Reported symptom
Windows shows “Not responding” during Silero v5.6 installation. Five voices
show the same 2% and the same 42.3/140.8 MiB. This screenshot is evidence of
the UI freeze, not a capture of the blocked thread stack.

## Fixed design
- One expandable card for each shared package: Silero v5.6 (five), Silero CIS
  (29 candidate speakers), standard Kokoro, Kokoro-RU Sveta/Masha. A single
  package progress, install/verify/repair/cancel; individual voice selection
  and available demos inside. Dima has its own graph; Piper and custom local
  voices remain separate. Search/engine/language/gender/source filters apply
  to the voices first, then group and paginate to preserve matching results.
- Shared Sveta/Masha install fetches one shared graph and both styles in a
  single explicit staged operation, preserving already verified assets.
  Publication is atomic at artifact level and rolls back newly published
  bytes if a filesystem error interrupts the bundle transaction; retry is
  possible. No change to source pins/permission model.
- Before: each 64 KiB network read also produced a queued Qt signal, which
  updated every visible card, causing repeated path resolution, label,
  layout and progress operations. On a 500 MiB artifact this can be 8,000+
  callbacks; smaller TLS reads make it worse.
- Now: workers publish into one thread-safe latest-only progress mailbox
  per package. A single GUI timer polls 150 ms; no GUI queue for network
  fragments, independent of how fast or slow the GUI is. One terminal event
  after installation or failure. Last 64 terminal statuses survive catalog
  filtering/window recreation during the application session. Card uses
  cached transfer identifier. Stage and current artifact MiB are shown
  separately from whole-package %. Successful completion is 100%.
- Window close: cooperative cancel, bounded two-second wait through timer,
  no unconditional Qt wait/join on the UI thread. Worker does not own Qt
  objects; forced process termination can leave an incomplete staging
  directory, never a published unverified package.
- Full model/registry refresh following installation moved to background,
  coalesced, snapshot applied on GUI. Picker filters use the snapshot;
  selection during refresh is deferred to the new snapshot. The initial
  real picker also avoids blocking model scans.
- Silero's previous 180 s wall-clock limit was too short on a slow
  connection. Digest-pinned runtime assets now get a size-based, hard
  bounded 3–60 minute per-file limit. Existing 15 s socket read timeout,
  expected size, SHA-256, allowed origins/redirects, path checks, explicit
  consent and offline policy retained. Other transfers retain their
  existing limits.
- Stage display: model, runtime Python, unpacking, dependencies, CPU install,
  validation, probe and publish. Model/CPU dependency files may be large.
  No model contents shipped in base portable; no hidden network on synthesis.

## Tested in this environment
107 PASS, 3 SKIP (110 targeted unittest, skipped interactive Qt checks);
100,000 progress publications tested with an intentionally suspended
consumer, terminal snapshot and nonblocking cancellation; slow-transfer
deadline exception vs generic deadline; group counts on actual release
index; shared Kokoro download deduplication and failure rollback; existing
CIS/Silero worker, security/voice import and audio plugin regressions.
JavaScript mobile-panel mocked test and compileall PASS. Added real Qt
heartbeat/grouping tests for when PyQt6/pytest are available; PyQt6 package
was unavailable in the current host. Native Windows cannot be asserted PASS.
The prior vendor and launcher were verified and reused, no new binary
dependencies or public GitHub publication.

## Windows acceptance
1. Unpack into a new directory and run Lindoma.exe. Open Catalog → Silero RU.
   Expect TWO package cards (v5.6 and CIS), not 34 separate transfer cards.
2. Expand each; model list is selectable; start one package installation.
   Expect one progress bar with whole-package progress and current file/stage.
   Move/resize the window, change filters, close/reopen the catalog; app
   remains responsive and shared install does not restart.
3. Cancel a transfer and retry. A stalled/disconnected connection should
   report failure rather than freeze. Reopen the catalog to see last error.
4. Complete installation from a stable network; preview two voices and
   select a non-first voice. Test chat at the user's 0.01% test volume.
5. Check main window, simple modes and picker remain interactive on completion.
   Close application during a download, check the process exits without
   blocking for an unbounded interval. Incomplete files must not be used.
