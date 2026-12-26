import unittest

from lindoma.voices.builtin_demos import lookup
from lindoma.voices.kokoro_ru_catalog import RU_NAMES


class TestKokoroRuDemos(unittest.TestCase):
    def test_exact_publisher_pins(self):
        for voice in RU_NAMES:
            d = lookup("kokoro", voice)
            self.assertIsNotNone(d)
            self.assertEqual(d.mode, "remote")
            self.assertIn(
                "huggingface.co/zaakirio/kokoro-ru/resolve/677a885b45978d2fba71d808ade1f6550aebbd0a/",
                d.source,
            )
            self.assertEqual(len(d.sha256), 64)
            self.assertTrue(190000 < d.size < 210000)
            self.assertIsNone(lookup("silero", voice))
