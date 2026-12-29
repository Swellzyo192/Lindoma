# Experimental integration on v0.5.4

This branch starts at the published `v0.5.4` commit `fff85be261e4f09e5b58863b674940497043d4a5`. It adapts the behavior and tests from the preserved earlier experimental snapshot `adb67be242df71536ec01cc209e03210d75e01ab`, rather than merging its implementation tree. Neither the old branch nor the stable release is modified. This is not a release or a merge proposal for `main`.

## Provenance and scope

| Source | Adaptation to the 0.5.4 architecture |
| --- | --- |
| #78–91 | Review existing behavior first. #78, #80–82, #85–91 were already covered; retain the release implementations. Recover only missing protections in #79 (dictionary conflicts), #83 (phrase rejection does not poison an instance) and #84 (bounded local-kit transfer). |
| #92, #104, #105 / `79d3612`, `03ca54f`, `8696461` | Opt-in bounded word-disguise matching, conservative separators, lookalikes, digit and repetition handling. Off by default. |
| #111 / `7e8def8`, `8ed8fdd` | Complete address suppression and five localized mention modes, using the existing filter policy before truncation and again after rewriting. #136's international separators are included here, without merging that PR. |
| #95 / `121d722`, `2c37def` | Offline English pronunciation in Test Chat with the selected Russian Silero voice. Default off; preserve the pinned lexicon and notices. No automatic stream-wide enablement. |
| #96 / `fea45dd` | Metadata-only diagnostics and a synthetic offline queue benchmark adapted to current event fields. The benchmark is not an audible latency measurement. |
| #107, #108, #109 / `f139c6e`, `44d1a9c`, `b8b2fb3`, `8696461` | Optional grouping of identical waiting messages, optional author announcement after completed playback, and focus mode before the speech cutoff. Default off; no extra platform API. |
| #112 / `f3a4493`, `adb67be` | Preserve all nine current settings sections in five adaptive groups; non-blocking dialogs, compact sidebar, delayed tooltips, and search over actual visible controls. |

Use the per-topic commits in this branch and the linked historical Issues as the transfer record. The original source stays reachable. Pending production PRs #92, #136 and #137 are separate review work, not automatically merged. No new CUDA or global offline-policy option is restored; neither was part of the selected stable release. No user account, credential, release tag, or runtime dependency is changed.

## Acceptance boundaries

The integration is tested using real Qt widgets and synthetic incoming messages, worker and playback boundaries. This does not establish native Windows DPI/accessibility, physical audible onset, real Twitch/YouTube authorization/metadata, actual listening, GPU or OBS behavior. The optional mixed-language preview requires native listening with installed voices before a stable release. The common filter intentionally remains bounded rather than a full RFC mailbox/URL parser or heavy moderation system. Mouse tooltip animation follows the native Qt/OS behavior; it is not independently timed here.


### Optional Latin author names (#108)

In Settings → Voice and audio → Pronunciation, enable author announcements and
**English names in Russian**. The additional option is off by default and applies
on the next stream connection, only for the five built-in Silero v5.6 RU voices.
It uses the verified offline dictionary for known name components and keeps
the original author identity for change/skip tracking. Unsafe, unknown or
too-long names are omitted entirely, leaving an otherwise approved message intact.
The option does not enable mixed-language message processing, change mention
rendering, use Test Chat aliases or switch voices. Listening and native Windows
acceptance remain separate.
