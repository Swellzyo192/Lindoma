from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from lindoma.core.message_filters import FilterSettings, MessageFilter
from lindoma.tts.mixed_ru_en import Adapted, Lexicon, MixedInputError, VOICES, adapt, checked_speech

VOICE = "silero_ru_baya"


class MixedEnglishExperiment(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.lexicon = Lexicon()

    def adapt(self, source: str) -> Adapted:
        return adapt(source, VOICE, self.lexicon, enabled=True)

    def spoken(self, source: str, **rules: object) -> str:
        policy = MessageFilter(settings=FilterSettings(cooldown_seconds=0, **rules))
        return checked_speech(source, VOICE, self.lexicon, policy, enabled=True, platform="twitch")

    def test_scope_and_disabled(self) -> None:
        text = "go next game"
        self.assertEqual(adapt(text, VOICE, None), Adapted(text))
        for voice in ("silero_cis_ru_baya", "piper_ru", "silero_custom_baya", "edge"):
            self.assertEqual(adapt(text, voice, None, enabled=True), Adapted(text))
        for voice in VOICES:
            self.assertEqual(adapt(text, voice, self.lexicon, enabled=True).text, "гоу некст гейм")

    def test_full_dictionary_preserves_variants(self) -> None:
        variants = self.lexicon.variants("read")
        self.assertIn("R EH1 D", variants)
        self.assertIn("R IY1 D", variants)
        self.assertTrue(self.lexicon.variants("'bout"))
        self.assertTrue(self.lexicon.variants("zywicki"))
        self.assertEqual(self.lexicon.variants("zzqxzzq"), ())
        for source in ("message", "tomorrow", "morning", "beautiful", "windows", "couldn't",
                       "world", "colonel", "choir", "tea", "comfortable", "water", "almost", "children"):
            value = self.adapt(source)
            with self.subTest(source=source):
                self.assertEqual(value.unknown, 0)
                self.assertNotEqual(value.text, source)
                self.assertTrue(value.text)

    def test_ordinary_vocabulary(self) -> None:
        words = """hello morning afternoon evening good night day today tomorrow yesterday later soon
        morning people friend family child children mother father parents brother sister house home
        apartment room bed door window kitchen table chair phone computer book paper pen money
        time week month year hour minute second happy sad tired hungry thirsty angry sorry please
        thank thanks welcome listen speak read write see hear know think feel want need like love
        work walk run eat drink sleep wake open close start stop come go look wait find give take
        make use change keep learn help play watch study remember forget understand explain answer
        question problem idea message person coffee tea water milk bread apple orange banana fruit
        food breakfast lunch dinner soup rice meat salad sugar salt weather sunny rainy cold warm
        hot cool clothes shoes jacket summer winter spring autumn beach mountain park shop market
        station train bus plane street city country music movie picture game beautiful important
        new old big small long short quick easy difficult right wrong clean dirty nice ready""".split()
        self.assertGreaterEqual(len(set(words)), 150)
        for word in set(words):
            with self.subTest(word=word):
                result = self.adapt(word)
                self.assertEqual(result.unknown, 0)
                self.assertTrue(result.text)
                self.assertNotRegex(result.text, r"[A-Za-z]")

    def test_content_and_idempotence(self) -> None:
        text = "Ёлка! I don’t know, go next game. 2026, 120 FPS, 0.5, 2-1, 50%, 1:0, 007!"
        output = self.adapt(text).text
        self.assertTrue(output.startswith("Ёлка! ай доунт ноу,"))
        self.assertTrue(output.endswith("2026, 120 эф пи эс, 0.5, 2-1, 50%, 1:0, 007!"))
        self.assertEqual(self.adapt(output).text, output)
        spoken = self.spoken(text)
        self.assertIn("эф пи эс", spoken)
        self.assertNotRegex(spoken, r"[A-Za-z0-9]")
        self.assertEqual(self.adapt("thank you! through").text, "сэнк ю! тру")
        self.assertEqual(self.adapt("CS2 RTX4090").text, "си эс два эр ти экс 4090")
        self.assertEqual(self.adapt("русский-game").text, "русский - гейм")

    def test_protected_unknown_and_bounded_input(self) -> None:
        for value in ("visit https://example.org/path", "me@example.com", "a@localhost",
                      "example.com", "пример.рф", "foo\u200bbar", "example．invalid", "https：／／example.com"):
            with self.subTest(value=value), self.assertRaises(MixedInputError):
                self.adapt(value)
        self.assertIn("зэд кью экс ви", self.adapt("привет Zqxv").text)
        self.assertEqual(self.adapt("привет hеllo 123"), Adapted("привет неизвестное слово 123", unknown=1))
        self.assertIn("неизвестное слово", self.adapt("привет \u65e5\u672c\u8a9e").text)
        with self.assertRaises(MixedInputError):
            self.adapt("FPS " * 220)
        with self.assertRaises(MixedInputError):
            self.adapt("a" * 1001)

    def test_original_and_final_moderation(self) -> None:
        for bad in ("game", "гейм"):
            with self.subTest(bad=bad), self.assertRaises(MixedInputError):
                self.spoken("привет game", swear_words=[bad])
        self.assertEqual(self.spoken("привет game", swear_words=["гейм"], swear_mode="replace",
                                     swear_replacement="скрыто"), "привет скрыто")
        with self.assertRaises(MixedInputError):
            self.spoken("привет Zqxv", swear_words=["кью"])
        with self.assertRaises(MixedInputError):
            self.spoken("120", swear_words=["двадцать"])
        with self.assertRaises(MixedInputError):
            self.spoken("game", swear_words=["game", "гейм"], swear_mode="replace", swear_replacement="game")

    def test_invalid_resource(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "asset"
            with self.assertRaisesRegex(MixedInputError, "lexicon_unavailable"):
                Lexicon(p)
            p.write_bytes(b"bad")
            with self.assertRaisesRegex(MixedInputError, "lexicon_invalid"):
                Lexicon(p)
        with self.assertRaises(MixedInputError):
            adapt("game", VOICE, None, enabled=True)
