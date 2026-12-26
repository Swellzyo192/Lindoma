"""Local speech filtering only; no Twitch/YouTube calls or downloaded lists."""

import json
import tempfile
import unittest
from pathlib import Path

from lindoma.core.filter_presets import PRESETS, enabled_ids
from lindoma.core.message_filters import (
    FilterSettings,
    MessageFilter,
    load_filter_settings,
    save_filter_settings,
)


def decision(text, p="twitch", ids=("twitch_profanity",), replace=False, custom=()):
    f = MessageFilter(
        FilterSettings(
            cooldown_seconds=0,
            preset_ids=list(ids),
            swear_words=list(custom),
            swear_mode="replace" if replace else "skip",
        )
    )
    return f.check("viewer", text, platform=p)


class StreamWordPresets(unittest.TestCase):
    def test_platform_exact_opt_in_and_default_off(self):
        for preset in PRESETS:
            text = preset.terms[0].upper()
            self.assertEqual(decision(text, p=preset.platform, ids=[preset.id]).action, "skip")
            for platform in [
                None,
                "manual",
                "twitch" if preset.platform == "youtube" else "youtube",
            ]:
                self.assertEqual(decision(text, p=platform, ids=[preset.id]).action, "keep")
            self.assertEqual(decision(text, p=preset.platform, ids=[]).action, "keep")

    def test_word_boundaries_and_whitelisted_forms(self):
        for text in (
            "класс",
            "Scunthorpe",
            "grasshopper",
            "cocktail",
            "shitake",
            "текст_хуйный",
            "bullshitter",
            "bullshit123",
            "Fuckingston",
        ):
            self.assertEqual(decision(text).action, "keep")
        for text in ("[ЁБАНЫЕ]", "«ебаные»", "ее, ёбаные", "е\u0308баные"):
            self.assertEqual(decision(text).action, "skip")

    def test_longest_phrase_and_original_unicode_preserved(self):
        text = "ＦＹＩ: WHAT\u00a0THE FUCK! И — Е\u0308БАНЫЕ."
        self.assertEqual(decision(text, replace=True).text, "ＦＹＩ: ***! И — ***.")
        self.assertEqual(decision("you are. worthless", ids=["twitch_insults"]).action, "keep")
        self.assertEqual(
            decision("you are   worthless", ids=["twitch_insults"], replace=True).text, "***"
        )
        self.assertEqual(decision("ты позо\u0301рище", ids=["twitch_insults"]).action, "skip")

    def test_manual_legacy_independent_and_no_regex(self):
        self.assertEqual(
            decision("Кролики!", p="youtube", ids=[], custom=["крол"], replace=True).text, "***ики!"
        )
        self.assertEqual(decision("abc", custom=[".*"]).action, "keep")
        self.assertEqual(decision("foo.*bar", custom=[".*"]).action, "skip")
        self.assertEqual(
            decision("keep secret shit end", custom=["secret shit"], replace=True).text,
            "keep *** end",
        )
        d = decision("тест fuck")
        self.assertEqual(d.text, "")
        self.assertNotIn("fuck", d.reason)

    def test_settings_merge_invalid_values_and_switch_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "settings.json"
            p.write_text(
                json.dumps(
                    {
                        "other": 1,
                        "filters": {
                            "keep": "yes",
                            "swear_words": ["мой"],
                            "preset_ids": ["youtube_insults", "unknown", "youtube_insults", {}, 1],
                        },
                    }
                )
            )
            s = load_filter_settings(p)
            self.assertEqual(s.preset_ids, ["youtube_insults"])
            s.preset_ids = ["twitch_profanity"]
            save_filter_settings(s, p)
            s.preset_ids = []
            save_filter_settings(s, p)
            data = json.loads(p.read_text())
            self.assertEqual(data["other"], 1)
            self.assertEqual(data["filters"]["keep"], "yes")
            self.assertEqual(
                (load_filter_settings(p).preset_ids, load_filter_settings(p).swear_words),
                ([], ["мой"]),
            )
            s.swear_words = ["z"] * 129
            with self.assertRaises(ValueError):
                save_filter_settings(s, p)
            self.assertEqual(load_filter_settings(p).swear_words, ["мой"])
            self.assertEqual(enabled_ids("youtube_insults"), ())

    def test_no_duplicates_counts_and_labels(self):
        self.assertEqual(len(PRESETS), 4)
        for p in PRESETS:
            self.assertEqual(len(p.terms), len(set(p.terms)))
            self.assertTrue(p.label_ru and p.label_en)
            self.assertLessEqual(len(p.terms), 128)
