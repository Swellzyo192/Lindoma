"""Desktop stream failure classification, bounded retry and moderation; no speaker/network."""
import unittest
from unittest.mock import Mock, patch

from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.stream_buffer import StreamOptions
from lindoma.tts.silero_engine import SileroTextError, SileroWorkerError
from tests.test_skip_current_pipeline import LocalListener, wait_for


class SileroFailureRuntime(unittest.TestCase):
    def controller(self, render, *, settings=None):
        listener = LocalListener()
        engine = Mock()
        heard = []
        c = SimpleModeController(engines={"silero": engine}, player=lambda data, vol: heard.append(data),
            listener_factory=lambda: listener, filter_settings=settings or FilterSettings(
                cooldown_seconds=0, max_message_age_s=0))
        c._synthesize = render
        c._log = Mock()
        self.addCleanup(c.stop, timeout=2)
        self.enterContext(patch.object(StreamOptions, "load", return_value=StreamOptions(depth=2)))
        c.start("localtest", "silero_ru_baya")
        self.assertTrue(listener.open.wait(2))
        return c, listener, heard, engine

    def test_isolated_failures_are_distinct_and_next_message_plays(self):
        sensitive = "not-for-diagnostic-export"
        def render(text, voice):
            if text == "тест модели":
                raise SileroWorkerError(sensitive, stage_code="model_system")
            if text == "тест звука":
                raise SileroWorkerError(sensitive, stage_code="audio")
            if text == "нечитаемая":
                raise SileroTextError(sensitive, stage_code="model_input")
            return b"sample", False
        render = Mock(side_effect=render)
        c, listener, heard, engine = self.controller(render)
        for text in ("нечитаемая", "тест модели", "тест звука", "нормально"):
            listener.push(text)
        self.assertTrue(wait_for(lambda: c.played == 1))
        self.assertTrue(c.running)
        self.assertEqual(render.call_count, 4)
        engine.cancel.assert_not_called()
        self.assertEqual(heard, [b"sample"])
        self.assertEqual([m.message for m in c.played_history], ["нормально"])
        self.assertEqual(c.drop_counts, {"unsupported_text": 1, "synthesis_failed": 2})
        errors = [x.kwargs for x in c._log.log.call_args_list if x.args == ("silero_failure",)]
        self.assertEqual([x["stage"] for x in errors], ["model_input", "model_system", "audio"])
        self.assertEqual(len({x["message_id"] for x in errors}), 3)
        self.assertNotIn(sensitive, str(c._log.mock_calls))

    def test_transient_retry_bounded_and_no_extra_play(self):
        exc = SileroWorkerError("IPC interrupted", stage_code="protocol", retryable=True)
        render = Mock(side_effect=[exc, exc, (b"next", False)])
        c, listener, heard, engine = self.controller(render)
        listener.push("один")
        listener.push("два")
        self.assertTrue(wait_for(lambda: c.played == 1))
        self.assertEqual(render.call_count, 3)
        engine.cancel.assert_called_once()
        self.assertEqual(heard, [b"next"])
        self.assertEqual(c.drop_counts, {"synthesis_failed": 1})

    def test_moderation_rechecked_for_normalized_and_alternate(self):
        seen = []
        def render(text, voice):
            seen.append(text)
            return b"sample", False
        settings = FilterSettings(cooldown_seconds=60, max_message_age_s=0,
                                  swear_words=["ёлка", "что-то"])
        c, listener, heard, engine = self.controller(render, settings=settings)
        listener.push("е\u0308лка", "first")
        listener.push("что‑то", "second")
        listener.push("можно", "third")
        self.assertTrue(wait_for(lambda: c.played == 2))
        self.assertEqual(seen, ["что‑то", "можно"])
        self.assertEqual(c.drop_counts, {"blocked_word": 1})
        self.assertFalse(c._allow_silero_typography("что‑то", "silero_ru_baya"))
        self.assertTrue(c._allow_silero_typography("что‑либо", "silero_ru_baya"))
        self.assertFalse(c._allow_silero_typography("что‑либо", "silero_cis_ru_example"))

    def test_exact_engine_call_only_grants_checked_alternative(self):
        def fake_speak(text, voice, **opts):
            return b"sample"
        c, listener, heard, engine = self.controller(None, settings=FilterSettings(
            cooldown_seconds=0, max_message_age_s=0, swear_words=["что-то", "ёлка"],
            swear_mode="replace", swear_replacement="замена"))
        # Use the real host adapter/timeout boundary rather than a mock renderer.
        del c._synthesize
        engine.has_warm_worker = True
        engine.speak.side_effect = fake_speak
        listener.push("е\u0308лка", "a")
        listener.push("что‑то", "b")
        listener.push("что‑либо", "c")
        self.assertTrue(wait_for(lambda: c.played == 3))
        calls = engine.speak.call_args_list
        self.assertEqual([call.args[0] for call in calls], ["замена", "что‑то", "что‑либо"])
        self.assertEqual([call.kwargs.get("allow_typographic_retry", False) for call in calls],
                         [False, False, True])
        self.assertEqual([m.message for m in c.played_history], ["замена", "что‑то", "что‑либо"])

    def test_latin_messages_do_not_consume_the_session_error_budget(self) -> None:
        c, listener, heard, engine = self.controller(None)
        del c._synthesize
        engine.has_warm_worker = True
        engine.speak.return_value = b"valid"
        for message in ("PogChamp", "LUL", "xD", "GG, привет"):
            listener.push(message)
        self.assertTrue(wait_for(lambda: c.played == 1))
        self.assertEqual(c.drop_counts, {"unsupported_text": 3})
        self.assertEqual(heard, [b"valid"])
        self.assertEqual(engine.speak.call_count, 1)
        self.assertEqual(engine.speak.call_args.args[:2], ("GG, привет", "silero_ru_baya"))
        self.assertTrue(c.running)
