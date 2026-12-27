"""Reproduce a data-only experimental lexicon from hash-pinned CMUdict text."""
from __future__ import annotations

import argparse
import hashlib
import re
import struct
from pathlib import Path

REVISION = "74790861f652b15e4ac49015a90074ad62a27690"
INPUT_HASH = "81917843c7f44ce2b094ac63873c2c7a4cf802040792c455ba3ca406891c3d22"
INPUT_SIZE = 3618488
MAGIC = b"CMU1"
KEY_COUNT = 126052
VARIANT_COUNT = 135166
VOWELS = ("AA", "AE", "AH", "AO", "AW", "AY", "EH", "ER", "EY", "IH", "IY", "OW", "OY", "UH", "UW")
CONSONANTS = ("B", "CH", "D", "DH", "F", "G", "HH", "JH", "K", "L", "M", "N", "NG", "P", "R", "S",
              "SH", "T", "TH", "V", "W", "Y", "Z", "ZH")
PHONE_SYMBOLS = set(CONSONANTS) | {v + s for v in VOWELS for s in "012"}


def build(source: Path) -> bytes:
    with source.open("rb") as fh:
        raw = fh.read(INPUT_SIZE + 1)
    if len(raw) != INPUT_SIZE or hashlib.sha256(raw).hexdigest() != INPUT_HASH:
        raise ValueError("CMUdict source hash or size mismatch")
    words: dict[str, list[str]] = {}
    n = 0
    for original in raw.decode("utf-8", errors="strict").splitlines():
        row = original.partition(" #")[0].split()
        token, *phones = row
        match = re.fullmatch(r"([a-z.'_-]{1,64})(?:\(([2-9])\))?", token)
        if (match is None or not 1 <= len(phones) <= 64
                or any(phone not in PHONE_SYMBOLS for phone in phones)):
            raise ValueError("invalid dictionary record")
        variants = words.setdefault(match.group(1), [])
        if (int(match.group(2) or 1) != len(variants) + 1
                or len(variants) >= 8):
            raise ValueError("invalid pronunciation variant order")
        variants.append(" ".join(phones))
        n += 1
    if len(words) != KEY_COUNT or n != VARIANT_COUNT:
        raise ValueError("unexpected vocabulary counts")
    index, data = bytearray(), bytearray()
    for key, variants in sorted(words.items()):
        index += struct.pack("<I", len(data))
        data += (key + "\t" + "|".join(variants) + "\n").encode("ascii")
    return MAGIC + struct.pack("<I", KEY_COUNT) + index + data


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("dictionary", type=Path)
    ap.add_argument("out", type=Path)
    args = ap.parse_args()
    data = build(args.dictionary)
    with args.out.open("xb") as fh:
        fh.write(data)
    print(len(data), hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    main()
