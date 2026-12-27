# Optional chat speech disguises

The speech filter never rewrites chat for matching or sends moderation actions to Twitch or YouTube. Existing literal filtering, platform scopes and the basic opt-in introduced in #92 retain their prior behavior. Both added options start off, including for profiles with the basic option already enabled.

- **Basic:** selected whole terms of at least four letters, fully dotted letters and mixed Cyrillic/Latin lookalikes.
- **Separators, digits and repeated letters:** also check maximal groups of single letters separated by spaces/tabs, internal hyphens, underscores or asterisks, and fully dotted single-character forms. A period inside multi-letter components is not removed (it may be a domain). A run of at least three identical letters can be compared with one or two copies; genuine double letters and other spelling differences are not generally folded. Mixed single/double stretches may intentionally remain unmatched.
- **Strict: entire word in the other script:** permits a single-script token to match a rule written entirely in the other script. This is independently opt-in under Basic; ordinary words can collide. For example the neutral user rule `COPE` can now match `СОРЕ` (Cyrillic). Test it with your own configured rules in Test Chat.

Extended/strict comparison table v1 is case-insensitive and uses the explicit equivalences
`a/а b/в c/с e/е h/н k/к m/м o/о p/р t/т x/х y/у`.
This is a small policy for case-insensitive glyph substitutions, not the full [Unicode UTS #39](https://www.unicode.org/reports/tr39/) skeleton. Extended Latin substitutions are
`0→o 1→i 3→e 4→a 5→s 7→t $→s !→i`; Cyrillic substitutions are
`0→о 3→з 4→ч 6→б`. They are target-script-specific and apply only to letter-bearing candidates. No standalone number is transliterated. The extended modes preserve Latin acute accents during the existing NFC matching pass; Russian stress, invisible characters and source offsets use existing moderation. Unsupported script pairs, ambiguous spelling changes, arbitrary fuzzy distance and other Unicode stylizations are not claimed.

The extra matcher checks selected whole words of at least four letters, not substrings of longer candidates. Spaced letters form one maximal group: a marker `marker` matches `m a r k e r` and `я, m a r k e r, и`, but not `m a r k e r x` or `я m a r k e r и`. A comma separates those groups. A three-letter marker such as `cat` is not matched as `c a t` even with all options enabled. The existing manual literal substring behavior is unchanged: `cat` still matches `educate`. Whole original messages are checked before truncation, and composed speech and retry candidates are rechecked; no hidden source or matching key is sent to TTS. The feature cannot guarantee prevention of all disguises.

Performance checks use synthetic ordinary and separator-rich 500/4096-character messages, one and 1,000 configured rules, warmed real `MessageFilter.check_content` calls, alternating configurations and paired elapsed-time deltas. See `scripts/experiments/benchmark_disguises.py`. These are experimental CPU measurements, not proof of worst-case native Windows latency. Keep additional modes disabled if their overhead or false positives are unsuitable.
