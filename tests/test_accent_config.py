import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from lindoma.tts import accent_config as a


class AccentConfigTest(unittest.TestCase):
    def test_default_and_compatibility(self):
        self.assertEqual(a.effective_mode("silero_cis", {}), "silero_stress")
        self.assertEqual(a.effective_mode("kokoro_ru", {}), "espeak")
        self.assertEqual(
            a.effective_mode("kokoro_ru", {"accent_modes": {"kokoro_ru": "auto"}}), "ruaccent"
        )
        self.assertEqual(
            a.effective_mode("kokoro_ru", {"accent_modes": {"kokoro_ru": "silero_stress"}}),
            "espeak",
        )

    def test_dictionary_bounds_and_validation(self):
        for invalid in [
            {"замок": "замок+"},
            {"кот": "к+иты"},
            {"кот": "ко+т"},
            {"кот": "к+о+т"},
            {"кот": "<script>"},
            {"кот": "К+ОТ", "КОТ": "к+от"},
        ]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                a.validate_dictionary(invalid)
        self.assertEqual(a.validate_dictionary({"Ёлка": "ё\u0301лка"}), {"ёлка": "+ёлка"})

    def test_manual_precedence_and_tokens(self):
        source = "Замок и зам+ок, замо\u0301к @замок https://foo.test/замок"
        marked = a.apply_dictionary(source, {"замок": "з+амок"})
        self.assertEqual(marked, "З+амок и зам+ок, зам+ок @замок https://foo.test/замок")
        self.assertEqual(
            a.prepare_cis(
                source,
                {
                    "accent_modes": {"silero_cis": "manual"},
                    "accent_dictionary": {"замок": "з+амок"},
                },
            ),
            (a.normalize_marks(source), "premarked"),
        )

    def test_preservation_and_alignment(self):
        self.assertEqual(
            a.preserve_explicit_marks("з+амок елка @ник", "зам+ок +ёлка @н+ик"), "з+амок +ёлка @ник"
        )
        with self.assertRaises(a.AccentNotReadyError):
            a.preserve_explicit_marks("кот", "кошка")

    def test_settings_transactions(self):
        with TemporaryDirectory() as td:
            p = Path(td) / "settings.json"
            a.set_mode("silero_cis", "manual", p)
            a.set_mode("kokoro_ru", "auto", p)
            a.set_dictionary({"ник": "н+ик"}, p)
            data = a.read_settings(p)
            self.assertEqual(a.get_mode("silero_cis", data), "manual")
            self.assertEqual(a.effective_mode("kokoro_ru", data), "ruaccent")
            self.assertEqual(a.get_dictionary(data), {"ник": "н+ик"})
            with self.assertRaises(ValueError):
                a.set_mode("kokoro_ru", "silero_stress", p)

    def test_dictionary_only_and_default(self):
        self.assertEqual(
            a.prepare_cis("Замок", {"accent_dictionary": {"замок": "з+амок"}}), ("З+амок", "auto")
        )
        self.assertEqual(
            a.prepare_cis(
                "Замок",
                {
                    "accent_modes": {"silero_cis": "dictionary"},
                    "accent_dictionary": {"замок": "з+амок"},
                },
            ),
            ("З+амок", "premarked"),
        )
        self.assertEqual(a.prepare_kokoro("Замок", {}), ("Замок", "espeak"))
