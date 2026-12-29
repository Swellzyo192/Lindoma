"""Data-only aliases for the English pronunciation experiment."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, cast

from lindoma.core.settings_store import load_settings, update_settings
from lindoma.user_paths import current

if TYPE_CHECKING:
    from collections.abc import Sequence

MAX_ENTRIES = 512
MAX_KEY = 64
MAX_WORDS = 8
MAX_VALUE = 128
MAX_TEXT = 104_000
_KEY = "english_pronunciation_aliases_v1"
_CYRILLIC = frozenset("абвгдеёжзийклмнопрстуфхцчшщъыьэюя")
_VOWELS = frozenset("аеёиоуыэюя")

INVALID_KEY = "key"
INVALID_VALUE = "value"
DUPLICATE = "duplicate"
FORMAT = "format"
TOO_LONG = "too_long"
TOO_MANY = "too_many"
CHANGED = "changed"


class AliasError(ValueError):
    def __init__(self, code: str, line: int = 0) -> None:
        self.code = code
        self.line = line
        super().__init__(code)


def _key_char(char: str) -> bool:
    return char.isalnum() or char == "_"


def _key_word(word: str) -> bool:
    return (
        bool(word)
        and any(char.isalnum() for char in word)
        and all(
            _key_char(char)
            or (
                char in "'-"
                and pos + 1 < len(word)
                and _key_char(word[pos + 1])
                and (_key_char(word[pos - 1]) if pos else char == "'")
            )
            for pos, char in enumerate(word)
        )
    )


def _valid_key(key: str) -> bool:
    if not 0 < len(key) <= MAX_KEY or not key.isascii():
        return False
    words = key.split(" ")
    return (
        len(words) <= MAX_WORDS
        and any(char.isalpha() for char in key)
        and all(_key_word(word) for word in words)
    )


def _value_part(part: str) -> bool:
    plain, stress, rest = part.lower().partition("+")
    return (
        bool(plain + rest)
        and all(char in _CYRILLIC for char in plain + rest)
        and (not stress or bool(rest and rest[0] in _VOWELS))
    )


def valid_pronunciation(value: str) -> bool:
    return 0 < len(value) <= MAX_VALUE and all(
        _value_part(part) for word in value.split(" ") for part in word.split("-")
    )


def _add(entries: dict[str, str], key: str, value: str, line: int) -> None:
    if not _valid_key(key):
        raise AliasError(INVALID_KEY, line)
    if not valid_pronunciation(value):
        raise AliasError(INVALID_VALUE, line)
    if key in entries:
        raise AliasError(DUPLICATE, line)
    if len(entries) >= MAX_ENTRIES:
        raise AliasError(TOO_MANY, line)
    entries[key] = value


def parse_dictionary(text: str) -> dict[str, str]:
    if len(text) > MAX_TEXT:
        raise AliasError(TOO_LONG)
    entries: dict[str, str] = {}
    for line, row in enumerate(text.split("\n"), 1):
        if not row.strip():
            continue
        raw_key, separator, raw_value = row.partition("=")
        if not separator:
            raise AliasError(FORMAT, line)
        key = raw_key.strip(" \r")
        value = raw_value.strip(" \r")
        _add(entries, key, value, line)
    return entries


def _rows(data: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    value = data.get(_KEY, {})
    if not isinstance(value, Mapping):
        raise AliasError(FORMAT)
    mapping = cast("Mapping[object, object]", value)
    if len(mapping) > MAX_ENTRIES:
        raise AliasError(TOO_MANY)
    rows: list[tuple[str, str]] = []
    for key, spoken in mapping.items():
        if not isinstance(key, str) or not isinstance(spoken, str):
            raise AliasError(FORMAT)
        if len(key) > MAX_KEY or len(spoken) > MAX_VALUE:
            raise AliasError(TOO_LONG)
        rows.append((key, spoken))
    return tuple(rows)


@dataclass(frozen=True)
class AliasBook:
    exact: Mapping[str, str]
    folded: Mapping[str, str | None]
    lengths: Mapping[str, int]

    def match(
        self, text: str, spans: Sequence[tuple[int, int]], index: int
    ) -> tuple[str, int] | None:
        start, end = spans[index]
        first = text[start:end].lower()
        count = self.lengths.get(first, 0)
        result: tuple[str, int] | None = None
        for next_index in range(index, min(index + count, len(spans))):
            left, right = spans[next_index]
            if next_index > index and text[end:left] != " ":
                break
            end = right
            if end - start > MAX_KEY:
                break
            key = text[start:end]
            spoken = self.exact.get(key) or self.folded.get(key.lower())
            if spoken is not None:
                result = spoken, next_index + 1
        return result


@lru_cache(maxsize=2)
def _compile(rows: tuple[tuple[str, str], ...]) -> AliasBook:
    exact: dict[str, str] = {}
    folded: dict[str, str | None] = {}
    lengths: dict[str, int] = {}
    for index, (key, spoken) in enumerate(rows, 1):
        _add(exact, key, spoken, index)
        lower = key.lower()
        previous = folded.get(lower, spoken)
        folded[lower] = spoken if previous == spoken else None
        first = lower.partition(" ")[0]
        lengths[first] = max(lengths.get(first, 0), key.count(" ") + 1)
    return AliasBook(exact, folded, lengths)


def load_aliases() -> AliasBook:
    return _compile(_rows(load_settings(current().settings_file)))


def load_dictionary() -> dict[str, str]:
    return dict(load_aliases().exact)


def save_dictionary(entries: Mapping[str, str], *, previous: Mapping[str, str]) -> None:
    if len(entries) > MAX_ENTRIES:
        raise AliasError(TOO_MANY)
    checked = _compile(tuple(entries.items()))

    def merge(data: dict[str, object]) -> None:
        saved = _compile(_rows(data))
        if saved.exact != previous:
            raise AliasError(CHANGED)
        data[_KEY] = dict(checked.exact)

    update_settings(current().settings_file, merge)
