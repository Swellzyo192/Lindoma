# Third-party notices and distribution boundaries

Lindoma's own source is distributed under its repository MIT license.
The Windows portable archive includes independent third-party works, identified
by exact version and wheel SHA-256 in `DEPENDENCIES.json`. Their license terms
remain applicable. The following entries are taken from the pinned wheel
metadata, not inferred from Lindoma's own MIT license.

| Included dependency | Version | Metadata license |
| --- | --- | --- |
| PyQt6 | 6.12.2 | GPL-3.0-only |
| PyQt6-Qt6 | 6.12.1 | LGPL v3 |
| PyQt6-sip | 13.13.2 | BSD-2-Clause |
| Piper TTS | 1.9.2 | GPL-3.0-or-later |
| Edge TTS | 7.4.2 | LGPL-3.0-only AND MIT |
| Kokoro ONNX | 0.4.7 | See bundled LICENSE and upstream source |
| CPython | 3.14.11 | Python Software Foundation license (embedded LICENSE.txt) |

Source and upstream license references:

- [PyQt6 source/terms](https://www.riverbankcomputing.com/software/pyqt/)
- [Qt source](https://code.qt.io/cgit/qt/)
- [Piper source](https://github.com/OHF-Voice/piper1-gpl)
- [Edge TTS source](https://github.com/rany2/edge-tts)
- [Kokoro ONNX source](https://github.com/thewh1teagle/kokoro-onnx)
- [CPython source](https://github.com/python/cpython/tree/v3.14.11)
- [NSIS source](https://nsis.sourceforge.io/Development)

Wheel license files, GPL/SIP bindings and notices are retained, and Compact
records the exact removed Qt files separately. The launcher is made with
pinned NSIS 3.11-1; the source script is provided. Before public distribution,
verify applicable complete corresponding-source/source-offer, attribution and
replacement/relinking requirements for the actual combined distribution.
A link or a binary license notice alone is not certification of compliance.
Do not describe the complete portable distribution as MIT-only.

Voice weights are separately licensed; the base portable ZIP ships no Silero
weights. In particular Silero v5.6 RU weights carry CC BY-NC-SA 4.0, and
Kokoro-RU weights have their own OpenRAIL terms; see model-specific notices.
An optional verified offline kit needs its separate notices and license acceptance.

The experimental local English pronunciation resource is derived from
[CMUdict, revision 74790861](https://github.com/cmusphinx/cmudict/tree/74790861f652b15e4ac49015a90074ad62a27690).
It is repacked into a deterministic indexed table retaining the full tested
vocabulary and pronunciation variants. The original redistribution terms and
disclaimer are included alongside the resource as
`src/lindoma/tts/assets/CMUDICT-LICENSE.txt` in the source/portable and as
`lindoma/tts/assets/CMUDICT-LICENSE.txt` in the wheel.
The derived data SHA-256 is
`595075318518c2893a50b878b74c538e9074147b5f5eab5df93572de3eabf3c8`.
