"""Conservative, local address-span detection for speech filtering, not validation."""
import unicodedata
from collections.abc import Iterator

_AT = frozenset("@＠")
_DOTS = frozenset(".。．｡")
_ATOM_EXTRA = frozenset(".!#$%&'*+-/=?^_`{|}~")


def _letter_or_number(char: str) -> bool:
    return char.isalnum() or unicodedata.category(char).startswith("M")


def _local_char(char: str) -> bool:
    return _letter_or_number(char) or char in _ATOM_EXTRA or unicodedata.category(char) in {"So", "Sk"}


def _local_start(text: str, end: int) -> int:
    if end and text[end - 1] == '"':
        # A quoted local part may contain spaces and escaped quotes.
        pos = end - 2
        while pos >= 0:
            if text[pos] == '"':
                slash = pos - 1
                while slash >= 0 and text[slash] == "\\":
                    slash -= 1
                if (pos - slash - 1) % 2 == 0:
                    return pos
                pos = slash
            else:
                pos -= 1
        end -= 1
    start = end
    while start and _local_char(text[start - 1]):
        start -= 1
    return start


def _domain_end(text: str, start: int) -> int:
    if start < len(text) and text[start] == "[":
        # Hide bracketed address literals as well; no DNS/IP validation or lookup.
        end = start + 1
        while end < len(text) and (_letter_or_number(text[end]) or text[end] in ".:%-_"):
            end += 1
        if end > start + 1 and end < len(text) and text[end] == "]":
            return end + 1
        return end if end > start + 1 else start
    end = start
    while end < len(text) and (_letter_or_number(text[end]) or text[end] in _DOTS or text[end] in "-_+"):
        end += 1
    while end > start and text[end - 1] in _DOTS:
        end -= 1  # Sentence-ending punctuation is not part of the address.
    return end


def _mailto_end(text: str, start: int) -> int:
    end = start + 7
    while end < len(text) and not text[end].isspace() and text[end] not in "<>":
        end += 1
    while end > start + 7 and text[end - 1] in ".,;!?)]}":
        end -= 1
    return end


def email_spans(text: str) -> Iterator[tuple[int, int]]:
    """Yield whole address-like spans. No external lookup or recursive decoding.

    Adjacent local/domain atoms are hidden even if malformed or single-label.
    A standalone leading @handle is not an address. Whitespace after @ is
    treated conservatively only with a dotted/bracketed domain; ordinary
    expressions such as ``2 @ 5`` stay untouched.
    """
    if "@" not in text and "＠" not in text and "mailto:" not in text.lower():
        return
    pos = 0
    while pos < len(text):
        if (text[pos:pos + 7].lower() == "mailto:"
                and (pos == 0 or not text[pos - 1].isalnum())):
            end = _mailto_end(text, pos)
            if end > pos + 7:
                yield pos, end
                pos = end
                continue
        if text[pos] not in _AT:
            pos += 1
            continue
        at = pos
        while pos < len(text) and text[pos] in _AT:
            pos += 1
        right = pos
        while right < len(text) and text[right].isspace():
            right += 1
        spaced = right != pos
        left_end = at
        if spaced:
            while left_end and text[left_end - 1].isspace():
                left_end -= 1
        left = _local_start(text, left_end)
        if left == left_end:
            continue
        end = _domain_end(text, right)
        if end == right or not any(char.isalnum() for char in text[right:end]):
            continue
        if spaced and not (any(char in _DOTS for char in text[right:end]) or text[right] == "["):
            continue
        while left and text[left - 1] in _AT:
            left -= 1
        yield left, end
        pos = end
