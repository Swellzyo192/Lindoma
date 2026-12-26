import unittest

from lindoma.tts.silero_text import SileroInputError
from lindoma.tts.silero_text import normalize_silero_text as norm
from lindoma.tts.silero_text import silero_fallback_text as alt


class SileroTextTests(unittest.TestCase):
    def test_plain(self):
        for text in (
            "+ёлка, Ёж и ruChat42: 20%!",
            "молок+о",
            "за́мок",
            "<speak>A&B</speak>",
            "CPU 5 GHz, № 24",
        ):
            self.assertEqual(norm(text), text)

    def test_boundaries(self):
        for separator in ("😀", "\x00", "\u200d", "\u202e", "\ufe0f", "👩‍💻", "1️⃣", "\n\t"):
            self.assertEqual(norm("до" + separator + "после"), "до после")

    def test_silent(self):
        for text in ("", "😎", "‍", "https://example.com/abc", "!!!"):
            with self.assertRaises(SileroInputError) as exc:
                norm(text)
            self.assertEqual(exc.exception.code, "no_speech")
        self.assertEqual(norm("до https://example.com/a после"), "до после")

    def test_limits(self):
        self.assertEqual(norm("я" * 1000), "я" * 1000)
        for text, code in ((None, "input_type"), ("а" * 1001, "input_length")):
            with self.assertRaises(SileroInputError) as exc:
                norm(text)
            self.assertEqual(exc.exception.code, code)

    def test_policy_must_check_both_forms(self):
        raw = "е\u0308лка"
        self.assertNotIn("ёлка", raw)
        self.assertIn("ёлка", norm(raw))
        self.assertEqual(alt("тест‑слово"), "тест-слово")

    def test_fallback(self):
        self.assertEqual(alt("«+ёж… ABC»"), '"+ёж... ABC"')
        self.assertIsNone(alt("plain +ёж 42"))
        self.assertIsNone(alt("да…", max_length=3))
