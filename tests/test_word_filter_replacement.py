"""Replacement is literal output data, never a regex template or loop."""

import json
import tempfile
import unittest
from pathlib import Path

from lindoma.core.message_filters import (
    FilterSettings,
    MessageFilter,
    load_filter_settings,
    save_filter_settings,
)


def check(
    text,
    phrase="слово скрыто фильтром",
    *,
    platform="twitch",
    mode="replace",
    custom=("fixture",),
    ids=(),
):
    s = FilterSettings(
        swear_words=list(custom), preset_ids=list(ids), swear_mode=mode, swear_replacement=phrase
    )
    return MessageFilter(s).check("viewer", text, platform=platform)


class WordReplacementTests(unittest.TestCase):
    def test_literal_insert_without_backreference_or_expansion(self):
        for phrase in (r"метка \1", r"\g<0>", "$1", "сигнал"):
            self.assertEqual(check("x FiXtUrE, fixture!", phrase).text, f"x {phrase}, {phrase}!")
        self.assertEqual(check("x fixture!", mode="skip").text, "")

    def test_each_preset_and_policy(self):
        for platform in ("youtube", "twitch"):
            for suffix, term in (("profanity", "shit"), ("insults", "asshole")):
                ids = [platform + "_" + suffix]
                self.assertEqual(
                    check("x " + term, platform=platform, ids=ids).text, "x слово скрыто фильтром"
                )
                self.assertEqual(
                    check(term, platform=platform, ids=ids, mode="skip").action, "skip"
                )
                other = "twitch" if platform == "youtube" else "youtube"
                self.assertEqual(check(term, platform=other, ids=ids).text, term)

    def test_union_overlaps_manual_and_builtin(self):
        self.assertEqual(check("ababa!", custom=["aba"]).text, "слово скрыто фильтром!")
        self.assertEqual(
            check("x very shit!", custom=["very shit"], ids=["twitch_profanity"]).text,
            "x слово скрыто фильтром!",
        )

    def test_conflict_or_invalid_fails_closed(self):
        for phrase in ("FIXTURE", "", "почти\nфраза", "x" * 81, "fuck"):
            result = check("a fixture", phrase, ids=["twitch_profanity"])
            self.assertEqual((result.action, result.text), ("skip", ""))
        result = check("x fixture", "other", custom=["fixture", "x other"])
        self.assertEqual((result.action, result.text), ("skip", ""))
        result = check("fixture are worthless", "you", ids=["twitch_insults"])
        self.assertEqual((result.action, result.text), ("skip", ""))
        self.assertEqual(check("a" * 65, "x" * 80, custom=["a"]).action, "skip")

    def test_storage_and_legacy_default(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "settings.json"
            p.write_text(
                json.dumps(
                    {"filters": {"swear_words": ["bad"], "swear_mode": "replace"}, "other": 2}
                )
            )
            s = load_filter_settings(p)
            self.assertEqual(MessageFilter(s).check("viewer", "Bad!").text, "***!")
            s.swear_replacement = "  скрыто  "
            save_filter_settings(s, p)
            self.assertEqual(load_filter_settings(p).swear_replacement, "скрыто")
            old = p.read_bytes()
            for phrase in ("bad", "", "x\r", 1, "x" * 81):
                s.swear_replacement = phrase
                with self.assertRaises(ValueError):
                    save_filter_settings(s, p)
                self.assertEqual(old, p.read_bytes())
            p.write_text(
                '{"filters":{"swear_mode":"replace","swear_words":["bad"],"swear_replacement":true}}'
            )
            self.assertEqual(MessageFilter(path=p).check("viewer", "bad").text, "")
