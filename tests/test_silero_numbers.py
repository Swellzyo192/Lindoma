"""Public chat and worker paths for Russian numerals; no real chat or speakers."""

import unittest

from lindoma.core.message_filters import FilterSettings
from lindoma.tts.silero_text import SileroInputError
from lindoma.tts.silero_text import prepare_silero_speech as prepare
from tests import test_silero_classified_worker as worker_tests
from tests import test_silero_failure_runtime as runtime_tests
from tests.test_skip_current_pipeline import wait_for


class Numbers(unittest.TestCase):
    def test_numeric_formats(self):
        cases = {
            "0": "ноль",
            "42": "сорок два",
            "5кг": "пять кг",
            "20%!": "двадцать процентов!",
            "У меня 12 яблок": "У меня двенадцать яблок",
            "21%": "двадцать один процент",
            "−2,5%": "минус две целых пять десятых процента",
            "0,001": "ноль целых одна тысячная",
            "№007": "номер ноль ноль семь",
            "1 000 002": "один миллион два",
            "23.12.2026": "двадцать третье декабря две тысячи двадцать шестого года",
            "2024-02-29": "двадцать девятое февраля две тысячи двадцать четвёртого года",
            "12:05": "двенадцать ноль пять",
            "0.5.2": "ноль точка пять точка два",
            "１２": "двенадцать",
            "уже сорок два": "уже сорок два",
        }
        for raw, expected in cases.items():
            for voice in ["silero_ru_baya", "silero_cis_ru_aigul"]:
                with self.subTest(raw=raw, voice=voice):
                    spoken = prepare(raw, voice)
                    self.assertEqual(spoken, expected)
                    self.assertEqual(prepare(spoken, voice), expected)

    def test_no_unrelated_language_or_engine_and_fail_closed_on_length(self):
        for other in ("silero_cis_uz_example", "edge-test", "kokoro-test"):
            self.assertEqual(prepare("42", other), "42")
        with self.assertRaises(SileroInputError) as err:
            prepare("7" * 500, "silero_ru_baya")
        self.assertEqual(err.exception.code, "expanded_length")
        self.assertEqual(
            prepare("код 0123456789012", "silero_ru_baya").split()[1:],
            [
                "ноль",
                "один",
                "два",
                "три",
                "четыре",
                "пять",
                "шесть",
                "семь",
                "восемь",
                "девять",
                "ноль",
                "один",
                "два",
            ],
        )

    def test_real_chat_pipeline_checks_generated_words_and_keeps_following_message(self):
        c, listener, heard, engine = runtime_tests.SileroFailureRuntime.controller(
            self,
            None,
            settings=FilterSettings(cooldown_seconds=0, max_message_age_s=0, swear_words=["сорок"]),
        )
        del c._synthesize
        engine.has_warm_worker = True
        engine.speak.side_effect = lambda text, *_a, **_kw: text.encode()
        listener.push("42", "one")
        listener.push("100", "two")
        self.assertTrue(wait_for(lambda: c.played == 1 and c.drop_counts))
        self.assertEqual(heard, ["сто".encode()])
        self.assertEqual(c.drop_counts, {"blocked_word": 1})
        self.assertEqual(c.played_history[-1].message, "сто")

    def test_numeric_suffix_after_old_200_character_limit_is_spoken(self):
        c, listener, heard, engine = runtime_tests.SileroFailureRuntime.controller(
            self, None, settings=FilterSettings(cooldown_seconds=0, max_message_age_s=0)
        )
        del c._synthesize
        engine.has_warm_worker = True
        engine.speak.side_effect = lambda text, *_a, **_kw: text.encode()
        prefix = "привет " * 35
        listener.push(prefix + "42", "viewer")
        self.assertTrue(wait_for(lambda: c.played == 1))
        self.assertEqual(heard, [(prefix + "сорок два").encode()])


class ActualWorker(unittest.TestCase):
    def test_expansion_overflow_fails_before_child_starts(self):
        from lindoma.tts.silero_engine import SileroExpandedLengthError

        worker_tests.FramedSynthesis.setUp(self)
        with self.assertRaises(SileroExpandedLengthError):
            self.engine.speak("7" * 500, self.voice)
        self.cmd.assert_not_called()

    def test_exact_model_input_at_normal_and_ssml_rates(self):
        # Use the real Engine.speak -> framed validated payload -> child
        # _synthesize -> apply_tts path. Check words at the mock model boundary.
        worker_tests.FramedSynthesis.setUp(self)
        cmd = self.cmd.return_value.copy()
        needle = '        if text=="systemfailure":'
        self.assertIn(needle, cmd[4])
        cmd[4] = cmd[4].replace(
            needle,
            """        if text != "сорок два":
            raise ValueError("unexpanded or changed number")
"""
            + needle,
        )
        self.cmd.return_value = cmd
        for speed in [1.0, 0.94, 1.35]:
            self.assertTrue(self.engine.speak("42", self.voice, speed).startswith(b"RIFF"))
