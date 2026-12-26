"""Saved moderation rules are an all-or-nothing snapshot before speech."""
import json
from itertools import product

import pytest

from lindoma.core.filter_presets import TEST_CHAT_SCOPE
from lindoma.core.message_filters import (
    FilterPolicyError, FilterSettings, MessageFilter, _manual_spans, _matching_copy, _merged_spans, _source_spans,
    load_filter_settings, save_filter_settings,
)


def profile(path, rules):
    path.write_text(json.dumps({"other": 1, "filters": rules}), encoding="utf-8")


@pytest.mark.parametrize("bad", [
    {"swear_words": "marker"}, {"swear_words": [3]}, {"swear_words": [None]},
    {"swear_words": [""]}, {"swear_words": ["x" * 101]}, {"swear_words": ["s"] * 1001},
    {"preset_ids": "twitch_insults"}, {"preset_ids": ["unknown"]},
    {"preset_ids": [{}]}, {"link_mode": []}, {"swear_mode": False},
    {"swear_mode": "replace", "swear_replacement": " "},
    {"swear_mode": "replace", "swear_words": ["marker"], "swear_replacement": "marker"},
])
def test_explicit_invalid_policy_stays_closed(tmp_path, bad):
    path = tmp_path / "settings.json"
    profile(path, bad)
    original = path.read_bytes()
    with pytest.raises(FilterPolicyError):
        load_filter_settings(path, strict=True)
    checker = MessageFilter(path=path)
    for source in (TEST_CHAT_SCOPE, "twitch", "youtube"):
        result = checker.check_content("ordinary message", platform=source)
        assert result.action == "skip" and not result.text
    with pytest.raises(FilterPolicyError):
        save_filter_settings(FilterSettings(), path)
    assert path.read_bytes() == original


def test_rc4_limits_and_replacement_round_trip(tmp_path):
    path = tmp_path / "settings.json"
    assert not MessageFilter(path=path).settings.swear_words and not path.exists()
    words = [f"entry{i:04d}" for i in range(999)] + ["z" * 100]
    profile(path, {"swear_words": words, "swear_mode": "replace", "swear_replacement": "signal"})
    settings = load_filter_settings(path, strict=True)
    assert settings.swear_words == words
    save_filter_settings(settings, path)
    assert json.loads(path.read_text(encoding="utf-8"))["other"] == 1
    checker = MessageFilter(path=path)
    for scope in (TEST_CHAT_SCOPE, "twitch", "youtube"):
        d = checker.check_content("prefix " + words[128] + " " + words[-1], platform=scope)
        assert d.text == "prefix signal signal"


def test_longest_alternatives_preserve_overlapping_coverage():
    # Compare against every literal at every offset, including intersections.
    words = ["a", "ab", "aba", "bab", "bb"]
    for chars in product("ab", repeat=5):
        text = "".join(chars)
        naive = [(i, i + len(w)) for w in words for i in range(len(text)) if text.startswith(w, i)]
        assert _merged_spans(_manual_spans(text, words)) == _merged_spans(naive)
    assert len(list(_manual_spans("x" * 4096, ["x" * n for n in range(1, 101)] * 10))) == 4096


def test_literal_union_is_preserved_in_original_unicode_offsets():
    import re
    # Compare against the previous one-regex-per-rule matcher, including
    # case-equivalent spellings, NFC clusters, stress marks and hidden formats.
    words = ["é", "éY", "И", "иТ", "итс", "K", "key", "İS", "island", "а.+"]
    text = "e\u0301Y И\u200bТс Key ıSland А.+"
    plain, offsets = _matching_copy(text)
    old = (
        m.span(1) for w in words
        for m in re.finditer(r"(?=(" + re.escape(_matching_copy(w)[0]) + r"))", plain, re.IGNORECASE)
    )
    assert _merged_spans(_source_spans(_manual_spans(plain, words), offsets)) == _merged_spans(_source_spans(old, offsets))
    assert MessageFilter(FilterSettings(swear_words=["marker"] * 1001)).check_content("text").action == "skip"
