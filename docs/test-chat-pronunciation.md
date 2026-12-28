# English in a Russian voice (Test Chat only)

Choose one of the five Silero v5.6 Russian voices and enable **English with a Russian accent (test)** in Test Chat. It is off by default. This is approximate pronunciation, not translation. It does not change the stream, voice, engine or network access. Russian words and numbers still use the ordinary Russian speech preparation. Short unknown English words are spelled out; long or unsupported words become a neutral spoken placeholder. Homographs use the first dictionary variant, not contextual disambiguation.

The lookup is local: no runtime download, new model, Python package or executable code in its data file. Known words use the CMU Pronouncing Dictionary, stored as an indexed, bounded byte table. It loads only when the enabled test actually prepares speech.

* Source: [CMUdict revision 74790861f652b15e4ac49015a90074ad62a27690](https://github.com/cmusphinx/cmudict/tree/74790861f652b15e4ac49015a90074ad62a27690), 3,618,488 bytes, SHA-256 `81917843c7f44ce2b094ac63873c2c7a4cf802040792c455ba3ca406891c3d22`.
* The deterministically generated `tts/assets/cmudict-v1.bin` contains 126,052 words and 135,166 pronunciation variants, 4,012,417 bytes, SHA-256 `595075318518c2893a50b878b74c538e9074147b5f5eab5df93572de3eabf3c8`. [Original reproducible builder](https://github.com/Swellzyo192/Lindoma/blob/121d722648153b0e89e3972369c12ec7c86d72c9/scripts/experiments/mixed_ru_en/build_lexicon.py).
* [CMUdict's redistribution notice](../src/lindoma/tts/assets/CMUDICT-LICENSE.txt) ships next to the dictionary in the wheel and portable package. The model licence is separate.
