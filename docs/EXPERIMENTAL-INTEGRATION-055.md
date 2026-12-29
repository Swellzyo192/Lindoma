# Experimental integration on v0.5.5

Independent local sandbox. The stable base is the published `v0.5.5` commit
`b211c22b438065875fb0680e93e0028ad77730d3`. The earlier verified 0.5.4 QA tree
`cf5900913e23a66f1fbfdb909bf197e05dab16f7` is preserved, not modified.
The sandbox is not a release or a proposal to merge the full experimental tree
into main. Stable specifications remain unchanged; Planned features here are
experiments only, not claims of agreement for production.

The old transfer record is [EXPERIMENTAL-INTEGRATION-054.md](EXPERIMENTAL-INTEGRATION-054.md).
This 0.5.5 sandbox carries forward the existing optional features and fixes, with
the following overlaps resolved against the stable implementation:

- Stable #153 link normalization and replacement recheck are combined with
  the experiment's full-address spans and post-rewrite protection.
- Stable #154 cancellation accounting is retained during author preparation
  and playback; the old #146 correction still applies the viewer limit only
  before the generated prefix, with a final hard limit of 1,000 characters.
- Stable #155 logger signatures omit viewer/channel fields at source. Keep
  only generic metadata filtering and the bounded rotated support report from
  #145, with debug text excluded from the exported report.
- Stable #156 packing and release gate remain untouched. #139 prepares a
  separate verified portable copy and its test fixtures on the existing
  optional path, not by changing the stable packer.
- Stable #157 names the four CIS languages in English, so the duplicate
  experimental implementation is not carried forward.
- Stable documentation, build configuration, CI, versions, specifications
  and existing regression tests take precedence. The only package-data
  addition is the experiment's already pinned pronunciation lexicon and
  license. No new runtime dependency is introduced.

All optional controls retain their existing safe defaults. Native Windows
GUI/DPI/accessible controls, real engines and audio-device behavior, live
Twitch/YouTube and portable migration on Windows still require acceptance.

## Waiting groups (#107, CH-3)

Rule 17: a joined group keeps its first place and expires from its newest
accepted member. Time spent paused or waiting for the voice to load does not
count toward expiry. The grouping window still starts at the first arrival;
a duplicate is counted once as grouped, not as a second playback.

The experiment keeps its existing narrower eligibility (including distinct
viewers, matching roles and unmodified text); extending these cases requires
a scope decision before any transfer. See `tests/unit/test_group_freshness.py`.

## Blocked words (SP-3, #104)

With disguise matching on, short whole words with Latin/Cyrillic lookalikes are
matched in either direction. Short spaced, dotted, stretched or whole-script
masks are not added. The switch is off in existing profiles. The stable
specification remains the baseline; `test_disguise_port.py` checks this sandbox
through the content filter and the stream's speech dispatch.

## VO-3 / D-09: user-provided pronunciation

For the five built-in Silero v5.6 RU voices, Settings → Pronunciation takes
both `творог = твор+ог` and `raid = рэйд` in the same editor. Saving a word
applies it to whole words in Test Chat and to the next stream message prepared.
It changes speech, not the queue's shown text. The existing per-profile stress
data stays readable by older versions; no entry is migrated automatically.
The earlier optional CMUdict experiment and its phrase overrides are still
Test Chat only. An explicit shared word takes precedence there as well.
Other voices, live lexicon conversion and automatic name guessing are not
part of this slice. No cloud contact, new download or release change.

### Mentions (#111): agreed criterion and unresolved default

VO-4 agrees only to reading a recognized `@Alex` without the sign. In the
sandbox the existing **Name only** choice does that without adding a word.
The two entry-point tests in `test_phrase_page.py` and `test_stream_text.py`
check that choice, with a stub voice, through Test Chat and the Twitch/YouTube
intake. An email is still hidden or skipped before mention rendering. The
five sandbox styles are not part of the production agreement.

A profile with no saved mention choice currently falls back to **For** in
the sandbox. Do not copy that default into main. Before transferring VO-4,
agree whether sign removal is unconditional (and update message rule 4 to
allow that difference) or opt-in (when off, rules 4 and 15 retain the
original shown text for the engine). The experiment cannot decide this for
the maintainers. Existing explicit sandbox choices remain untouched.
