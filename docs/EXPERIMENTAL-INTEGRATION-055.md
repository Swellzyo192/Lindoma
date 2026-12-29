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
