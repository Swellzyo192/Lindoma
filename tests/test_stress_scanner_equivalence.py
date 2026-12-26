"""Differential proof against the former stress regex; no speech or network."""
from collections.abc import Sequence
from itertools import product
import random
import re
from unittest.mock import patch

from lindoma.core import message_filters as filters

# Oracle only. Production now uses the explicit scanner, not a regular expression.
_LEGACY_MARKED = re.compile(
    r"(?<![\w+])[А-Яа-яЁё]*\+[АЕЁИОУЫЭЮЯаеёиоуыэюя][А-Яа-яЁё]*(?![\w+])"
)
Span = tuple[int, int]
MappedText = tuple[str, list[Span]]


def _legacy_positions(text: str) -> list[int]:
    return [text.index("+", match.start(), match.end()) for match in _LEGACY_MARKED.finditer(text)]


def _legacy_copy(text: str, spans: Sequence[Span]) -> MappedText | None:
    marks = set(_legacy_positions(text))
    if not marks:
        return None
    parts: list[str] = []
    offsets: list[Span] = []
    prefix: int | None = None
    for pos, (char, (left, right)) in enumerate(zip(text, spans)):
        if pos in marks:
            prefix = left
            continue
        parts.append(char)
        offsets.append((min(prefix, left) if prefix is not None else left, right))
        prefix = None
    return "".join(parts), offsets


def _assert_equivalent(text: str) -> None:
    assert list(filters._stress_marker_positions(text)) == _legacy_positions(text), repr(text)
    normalized, spans = filters._matching_copy(text)
    assert filters._stressless_copy(normalized, spans) == _legacy_copy(normalized, spans), repr(text)


def test_unicode_word_boundary_definition_matches_legacy_regex() -> None:
    # Python's regex \w and str.isalnum() + underscore must agree on every
    # code point, including non-Latin alphabets, non-decimal numerals, marks,
    # private-use/unassigned code points and surrogate code points.
    legacy_word = re.compile(r"[\w+]")
    for codepoint in range(0x110000):
        char = chr(codepoint)
        assert bool(legacy_word.fullmatch(char)) == (char.isalnum() or char in "_+")


def test_exhaustive_short_strings_match_legacy_regex() -> None:
    # 111,111 distinct strings; cover vowels (including Ё), consonants,
    # marker doubling, non-Russian word characters and non-word boundaries.
    alphabet = ("а", "Ё", "Б", "+", "2", "x", "_", "\u0301", "!", " ")
    for length in range(6):
        for letters in product(alphabet, repeat=length):
            text = "".join(letters)
            assert list(filters._stress_marker_positions(text)) == _legacy_positions(text), repr(text)


def test_deterministic_random_unicode_and_source_spans_match_legacy() -> None:
    rng = random.Random(40)
    # Mix broad Unicode with valid stress words, alternate spellings and
    # boundaries that are easily overlooked in a hand-written scanner.
    tokens = ("пров+ерка", "+окно", "ё", "е\u0308", "й", "и\u0306", "пр+ивет", "прове\u0301рка", "пров\u200b+ерка", "_",
              "C++", "2+3", "а+б", "++а", "+а+", "ї", "Ӂ", "𝕩", "𐐀", "Ⅳ", "²", "π", "中", "\u0308", "\u200d",
              "\u1100\u1161", "@", "!", "\n", "+", " ")
    for _ in range(5000):
        text = "".join(rng.choice(tokens) if rng.random() < 0.8 else chr(rng.randrange(0x110000))
                       for _ in range(rng.randrange(0, 30)))
        _assert_equivalent(text)
    for text in ("", "C++", "2+3", "а+б", "пров+ерка42", "xпров+ерка", "_пров+ерка", "пров+ерка_", "пров++ерка",
                 "пр+ов+ерка", "пров+ерка+", "пров+ерка²", "пров+ерка𝕩", "до (+окно), про\u200bв+ерка!", "\u0301+окно"):
        _assert_equivalent(text)


def test_same_replacement_and_overlapping_source_spans_as_legacy() -> None:
    # Includes old literal '+' rules alongside bare Russian and overlapping
    # partial words, so alternative spellings must union with original rules.
    texts = ("до (+окно), пров+ерка; C++ 2+3 сл+ово и про\u200bв+ерка!",
             "пров+ерка пров+ерка!", "пров+ерка_", "пров\u200b+ерка", "+окно", "е\u0308лка ё+лка", "пр+оверка")
    policies = (filters.FilterSettings(swear_words=["проверка", "окно", "верка", "ерка"], swear_mode="replace", swear_replacement="скрыто"),
                filters.FilterSettings(swear_words=["+", "проверка", "пров+ерка"], swear_mode="replace", swear_replacement="скрыто"),
                filters.FilterSettings(swear_words=["проверка"], swear_mode="replace", swear_replacement="пров+ерка"),
                filters.FilterSettings(swear_words=["проверка", "окно"]))
    for settings in policies:
        checker = filters.MessageFilter(settings)
        for text in texts:
            new = checker.check_content(text, platform="twitch")
            new_hits = tuple(list(hits) for hits in filters._word_hits(text, settings, "twitch"))
            with patch.object(filters, "_stressless_copy", side_effect=_legacy_copy):
                old = checker.check_content(text, platform="twitch")
                old_hits = tuple(list(hits) for hits in filters._word_hits(text, settings, "twitch"))
            assert new == old
            assert new_hits == old_hits


def test_long_runs_are_never_restarted_in_the_middle() -> None:
    good = "б" * 8192 + "+а" + "б" * 8192
    for text, expected in ((good, [8192]), (good + "x", []), ("_" + good, []),
                           (good + "+ё", []), ("!" + good + "!" + good, [8193, len(good) + 8194]),
                           ("б" * 100_000 + "+", [])):
        assert list(filters._stress_marker_positions(text)) == expected
