# English in a Russian voice (Test Chat only)

Choose one of the five Silero v5.6 Russian voices and enable **English with a Russian accent (test)** in Test Chat. It is off by default. This is approximate pronunciation, not translation. It does not change the stream, voice, engine or network access. Russian words and numbers still use the ordinary Russian speech preparation. Short unknown English words are spelled out; long or unsupported words become a neutral spoken placeholder. Homographs use the first dictionary variant, not contextual disambiguation.

The lookup is local: no runtime download, new model, Python package or executable code in its data file. Known words use the CMU Pronouncing Dictionary, stored as an indexed, bounded byte table. It loads only when the enabled test actually prepares speech.

* Source: [CMUdict revision 74790861f652b15e4ac49015a90074ad62a27690](https://github.com/cmusphinx/cmudict/tree/74790861f652b15e4ac49015a90074ad62a27690), 3,618,488 bytes, SHA-256 `81917843c7f44ce2b094ac63873c2c7a4cf802040792c455ba3ca406891c3d22`.
* The deterministically generated `tts/assets/cmudict-v1.bin` contains 126,052 words and 135,166 pronunciation variants, 4,012,417 bytes, SHA-256 `595075318518c2893a50b878b74c538e9074147b5f5eab5df93572de3eabf3c8`. [Original reproducible builder](https://github.com/Swellzyo192/Lindoma/blob/121d722648153b0e89e3972369c12ec7c86d72c9/scripts/experiments/mixed_ru_en/build_lexicon.py).
* [CMUdict's redistribution notice](../src/lindoma/tts/assets/CMUDICT-LICENSE.txt) ships next to the dictionary in the wheel and portable package. The model licence is separate.


## Personal pronunciations

Open **Settings → Voice and audio → Pronunciation → English pronunciation**. Enter one
literal phrase and approximate Cyrillic pronunciation per line (e.g.
`good game = гуд гейм` or `Alex = алекс`), then Save pronunciations.
A leading plus before a vowel can mark stress within each Russian syllable
(e.g. `coffee = к+офи`). Delete lines to remove entries; an empty saved
dictionary restores built-in pronunciations. The stress dictionary remains separate.

The longest matching complete phrase wins, then exact casing, then an
unambiguous case-insensitive match; if case variants disagree and neither
matches exactly, built-in pronunciation takes over. Literal keys are at most
64 ASCII characters and eight tokens; values are at most 128 characters of
Russian words, optional hyphens and valid stress. Maximum 512 rows.
Apostrophes, hyphens, underscore and digits are allowed in keys, not URLs,
email addresses, regular expressions or markup. Aliases are applied once
and are subject to the same moderation as all other text. Validation and
atomic profile storage preserve the draft and saved settings on failure.
No network, import or executable data is required.

Unknown CamelCase names are split into recognizable components first
(e.g. a name formed from `Night` and `Fox`); unknown short ASCII
components are spelled by letter and long unknown parts use the neutral
placeholder rather than a guessed pronunciation. The dictionary still
does not provide native bilingual model output or contextual homograph
disambiguation. Dedicated JSON import/export and automatic live-stream
use remain outside this Test Chat trial.
