import io
import threading
import time
import unittest
import wave
from unittest.mock import patch

from lindoma.tts.silero_selfcheck import CASES, Result, run_check


def sample():
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        w.writeframes(b"\x00\x01" * 50)
    return out.getvalue()


class Engine:
    def __init__(self):
        self.calls = []
        self.ready = True
        self.closed = False
        self.audio = sample()

    def is_ready(self, vid):
        return self.ready

    def speak(self, text, voice, speed, *, cancel_event, allow_typographic_retry=False):
        assert allow_typographic_retry is True
        self.calls.append((text, voice, speed))
        return self.audio

    def close(self):
        self.closed = True


class CorpusTest(unittest.TestCase):
    def probe(self, engine, event=None):
        logs = []
        res = run_check(
            event or threading.Event(),
            engine_factory=lambda **kw: engine,
            record=lambda key, **kw: logs.append((key, kw)),
        )
        return res, logs

    def test_speeds_audio_and_metadata_only(self):
        engine = Engine()
        result, logs = self.probe(engine)
        self.assertEqual(result, Result(4, 4, "ok"))
        self.assertEqual(engine.calls, [(text, "silero_ru_baya", speed) for text, speed in CASES])
        self.assertTrue(engine.closed)
        self.assertEqual({key for key, _ in logs}, {"silero_selfcheck"})
        for i, (_, fields) in enumerate(logs, 1):
            self.assertEqual(set(fields), {"case", "stage", "engine", "duration_ms", "outcome"})
            self.assertEqual(
                (fields["case"], fields["stage"], fields["outcome"]), (i, "audio", "ok")
            )

    def test_missing_and_cancellation(self):
        engine = Engine()
        engine.ready = False
        self.assertEqual(self.probe(engine)[0], Result(0, 0, "not_ready"))
        self.assertFalse(engine.calls)
        cancel = threading.Event()
        cancel.set()
        result, logs = self.probe(engine, cancel)
        self.assertEqual(result, Result(0, 0, "cancel"))
        self.assertEqual(logs[0][1]["outcome"], "cancelled")

    def test_zero_and_truncated_pcm_and_unknown_errors(self):
        for bad in (b"", sample()[:-1], sample()[:44] + bytes(100)):
            e = Engine()
            e.audio = bad
            self.assertEqual(self.probe(e)[0], Result(0, 4, "audio"))
        e = Engine()
        with patch.object(e, "speak", side_effect=ValueError("private error not for log")):
            result, logs = self.probe(e)
        self.assertEqual(result, Result(0, 1, "protocol"))
        self.assertNotIn("private", str(logs))


try:
    from PyQt6.QtWidgets import QApplication as _QtApplication
except ImportError:
    _QtApplication = None


@unittest.skipUnless(_QtApplication, "Qt Widgets required")
class PanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_real_button_and_exclusion_cancel_resume(self):
        from lindoma.ui.diagnostics_panel import DiagnosticsPanel
        from lindoma.ui.preview_controller import preview_controller

        output = preview_controller()
        panel = DiagnosticsPanel()
        panel.show()
        self.addCleanup(panel.close)
        other = object()
        output.begin(other)
        self.assertFalse(panel.check_button.isEnabled())
        output.finish(other)
        output.set_streaming(True)
        self.assertFalse(panel.check_button.isEnabled())
        output.set_streaming(False)
        entered = threading.Event()

        def run(event, **kw):
            entered.set()
            event.wait(3)
            return Result(0, 1, "cancel")

        def wait_until(callback):
            deadline = time.monotonic() + 3
            while not callback() and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.005)
            self.assertTrue(callback())

        with patch("lindoma.tts.silero_selfcheck.run_check", side_effect=run):
            panel.check_button.click()
            wait_until(entered.is_set)
            self.assertTrue(output.busy)
            self.assertIsNone(output.begin(other))
            panel.cancel_check.click()
            wait_until(panel.check_button.isEnabled)
            self.assertFalse(output.busy)
            self.assertIn("0/4", panel.check_status.text())

        # Exercise the actual local-only, not-installed flow via the same button.
        with patch("lindoma.tts.silero_engine.SileroEngine.is_ready", return_value=False):
            panel.check_button.click()
            wait_until(panel.check_button.isEnabled)
            self.assertNotIn("PASS", panel.check_status.text())
            self.assertIn("Silero v5.6", panel.check_status.text())
