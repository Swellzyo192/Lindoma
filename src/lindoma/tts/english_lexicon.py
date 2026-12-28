"""Look up an English pronunciation without unpacking 126,052 words into Python objects."""

from __future__ import annotations

import hashlib
import struct
from functools import cache
from pathlib import Path

from lindoma.tts.silero_text import SileroInputError

ASSET = Path(__file__).with_name("assets") / "cmudict-v1.bin"
ASSET_SIZE = 4_012_417
ASSET_SHA256 = "595075318518c2893a50b878b74c538e9074147b5f5eab5df93572de3eabf3c8"
KEY_COUNT = 126_052
_U32 = struct.Struct("<I")
_HEADER = 8
_MAX_KEY = 64
_PAYLOAD = _HEADER + KEY_COUNT * _U32.size
LEXICON = "english_lexicon"


class Lexicon:
    def __init__(self, path: Path = ASSET) -> None:
        try:
            with path.open("rb") as stream:
                self._data = stream.read(ASSET_SIZE + 1)
        except OSError as exc:
            raise SileroInputError(LEXICON) from exc
        if len(self._data) != ASSET_SIZE or hashlib.sha256(self._data).hexdigest() != ASSET_SHA256:
            raise SileroInputError(LEXICON)

    def variants(self, word: str) -> tuple[str, ...]:
        if not word.isascii() or len(word) > _MAX_KEY:
            return ()
        key = word.lower().encode("ascii")
        lo, hi = 0, KEY_COUNT
        while lo < hi:
            mid = (lo + hi) // 2
            start = _PAYLOAD + int(_U32.unpack_from(self._data, _HEADER + mid * _U32.size)[0])
            tab = self._data.index(b"\t", start)
            found = self._data[start:tab]
            if found < key:
                lo = mid + 1
            elif found > key:
                hi = mid
            else:
                end = self._data.index(b"\n", tab)
                return tuple(self._data[tab + 1 : end].decode("ascii").split("|"))
        return ()


@cache
def load_lexicon() -> Lexicon:
    return Lexicon()
