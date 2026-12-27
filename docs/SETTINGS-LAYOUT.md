# Settings navigation experiment (#112)

The desktop remains Qt and retains one modeless Settings window. The five-category layout moves existing owners, not settings data. There is no global Apply All.

## Inventory and apply boundaries

| Former section | New category/card | Existing controls and actions |
|---|---|---|
| Appearance | General / Appearance | Theme and five accents apply immediately; system/Russian/English interface choice persists and takes effect next launch; reset restores only theme and accent. |
| Appearance | General / Network and privacy | Offline mode and optional Edge catalog refresh at startup; restart closes existing network connections. Existing validation and policy error handling remain. |
| Connections | Chat / Connections | Existing Twitch account widget and status, browser sign-in, device-code and advanced client ID, verification, logout and YouTube setup. No second editor, token display or new network activity. |
| Chat filters | Chat / Limits, Words and links | Independent live/Test Chat character limits, cooldown, expiry, Twitch/YouTube presets, basic/extended/whole-script disguise checks, link/email policy, skip/replace, replacement phrase, personal list, counts and reload. One Save Filters; applies immediately to new Test Chat requests and to the next live connection. |
| Performance | Chat / Repeated messages and focus | #107 duplicate switch and 2–5s window are saved independently; update only their own stream keys, preserve other performance drafts; disable grouping while author speech is on. Existing focus editor (#109) stays in Stream speech, reached here by a direct link; changes affect new intake only. |
| Stress | Voice and sound / Stress and dictionary | Existing per-engine frontend, explicit readiness check, RUAccent install/cancel, CIS catalog link, and shared dictionary save. No component installation or checking merely from navigation. The local English experiment (#95) remains the unique Test Chat checkbox; the link opens Test Chat without changing the selected voice. |
| Stress | Voice and sound / Mentions and author | Separate existing editors and saves for #111 and #108; mention settings affect next Test Chat request/next stream connection; author announcements affect next live connection only. |
| Audio | Voice and sound / Audio output | Direct link to actual stream output and volume controls. Output-device selection takes effect next session; no duplicate sliders. |
| Plugins | Voice and sound / Voice effects | Existing RVC state, advanced settings, host/port/model, Test Chat/live switches, fallback, Save and Disable. External refresh retains unsaved drafts. |
| Performance | Performance / Compute | Explicit hardware verification, per-engine device/CPU threads, recommendation and save; optional verified CUDA install/cancel, with unchanged confirmation. Device preference applies to next session; loaded engines may need restart. |
| Performance | Performance / Queue and latency, Silero management | Existing prefetch, gap, capacity, warmup/retention/recovery, queue Save, restart/unload. Save updates controller options at their existing safe boundaries; queue capacity remains next session. Link to Chat age/cooldown rather than duplicating. |
| Diagnostics | Diagnostics / Checks, Report | Explicit silent Silero check/cancel; diagnostic export and existing sanitized timing/support records. |
| About build | Diagnostics / About build | Version and source ID, read-only/copyable; explicit copy button copies only the displayed build text. |

Navigation keeps one independent draft per owner. Closing Settings retains drafts until application exit; existing individual Save buttons are the only commit actions. The local **Search settings** field above the content finds existing controls and Save actions by bilingual title or curated keyword and displays their category/card path. Selecting a result reveals and, where available, focuses the real control; it never saves or installs anything automatically. Search results are shown only in the content area and do not replace the sidebar. Clearing the query or pressing Escape restores the previous category and drafts. The index contains only static metadata, never current settings values, paths or accounts. No fuzzy search, external service or new dependencies are used.

## Sidebar

The sidebar has two physical states: full labels with line icons, or icon-only with full localized hover/accessibility names. A native horizontal Qt splitter and collapse button control it. Its minimum is measured for the icon/touch target (55 logical pixels on the tested Qt font); expanded minimum is the longest localized label at the current font plus the icon and padding. Expanded default is 208 logical pixels (increased when the font requires more); the maximum is 320 logical pixels, further limited by actual content space. Intermediate drag widths below the label threshold snap to icon-only rather than chopping text. Shrinking the window temporarily compacts if needed; enlarging restores the preferred expanded width, while explicit collapse remains compact. The preference is stored atomically in the additive `settings_sidebar` key (collapsed state and last expanded width).

Compact hover labels appear after 400 ms, with a 120 ms opacity fade when the desktop allows Qt tooltip fades; no fade is forced in offscreen or disabled-motion environments. They cancel on exit/click, navigation, drag, resize, and close, and do not receive input or focus.
