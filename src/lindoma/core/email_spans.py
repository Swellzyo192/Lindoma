"""Conservative address spans, without validating or looking up recipients."""

from __future__ import annotations

import unicodedata
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

Span = tuple[int, int]
_AT = frozenset("@＠")
_DOTS = frozenset(".。．｡\u2024")
_LOCAL_EXTRA = frozenset(".!#$%&'*+-/=?^_`{|}~")
_MAILTO = "mailto:"


def _local_char(char: str) -> bool:
    return (
        char.isalnum()
        or char in _LOCAL_EXTRA
        or unicodedata.category(char).startswith("M")
        or unicodedata.category(char) in {"So", "Sk"}
    )


def _quote_start(text: str, end: int) -> int:
    index = end - 2
    while index >= 0:
        if text[index] == '"':
            start = index
            while start and text[start - 1] == "\\":
                start -= 1
            if (index - start) % 2 == 0:
                return index
            index = start
        index -= 1
    return end


def _local_start(text: str, end: int) -> int:
    if end and text[end - 1] == '"':
        return _quote_start(text, end)
    start = end
    while start and _local_char(text[start - 1]):
        start -= 1
    return start


def _domain_char(char: str) -> bool:
    return (
        char.isalnum()
        or char in _DOTS
        or char in "-_+"
        or unicodedata.category(char).startswith("M")
    )


def _domain_end(text: str, start: int) -> int:
    if start < len(text) and text[start] == "[":
        end = start + 1
        while end < len(text) and (text[end].isalnum() or text[end] in ".:%-_"):
            end += 1
        return end + 1 if end < len(text) and text[end] == "]" else start
    end = start
    while end < len(text) and _domain_char(text[end]):
        end += 1
    while end > start and text[end - 1] in _DOTS:
        end -= 1
    return end


def _address_end(text: str, start: int) -> int:
    end = _domain_end(text, start)
    if end > start and (text[start] == "[" or not _DOTS.isdisjoint(text[start:end])):
        return end
    return start


def without_format_chars(text: str) -> tuple[str, list[int]]:
    chars: list[str] = []
    offsets: list[int] = []
    for pos, char in enumerate(text):
        if unicodedata.category(char) != "Cf":
            chars.append(char)
            offsets.append(pos)
    return "".join(chars), offsets


def _mailto_end(text: str, start: int) -> int:
    end = start + len(_MAILTO)
    while end < len(text) and not text[end].isspace() and text[end] not in "<>":
        end += 1
    return start + len(text[start:end].rstrip(".,;!?)]}"))


def _raw_spans(text: str) -> Iterator[Span]:
    pos = 0
    while pos < len(text):
        if text[pos : pos + len(_MAILTO)].lower() == _MAILTO and (
            not pos or not text[pos - 1].isalnum()
        ):
            end = _mailto_end(text, pos)
            if end > pos + len(_MAILTO):
                yield pos, end
                pos = end
                continue
        if text[pos] in _AT:
            left = _local_start(text, pos)
            right = _address_end(text, pos + 1)
            if left < pos and right > pos + 1:
                yield left, right
                pos = right
                continue
        pos += 1


def email_spans(text: str) -> Iterator[Span]:
    if _AT.isdisjoint(text) and _MAILTO not in text.lower():
        return
    clean, offsets = without_format_chars(text)
    for left, right in _raw_spans(clean):
        yield offsets[left], offsets[right - 1] + 1
