"""Offline regression suite. No network, ML runtime or sound device needed."""

import asyncio
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lindoma.core.diagnostics import _safe_event
from lindoma.core.message_filters import FilterSettings
from lindoma.core.runtime import SimpleModeController
from lindoma.core.stream_buffer import StreamOptions
from lindoma.tts import silero_worker
from lindoma.tts.silero_engine import SileroEngine, SileroTextError, SileroWorkerError
from lindoma.tts.silero_text import prepare_silero_speech

VOICE = "silero_ru_baya"


class Streaming(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.audio = []
        self.calls = []
        self.c = c = SimpleModeController(
            engines={"silero": Mock()}, filter_settings=FilterSettings()
        )
        c.options = StreamOptions()
        c._engine_name, c._voice_id = "silero", VOICE
        c._log = Mock()
        c._thread = threading.current_thread()

        def render(text, voice):
            self.calls.append((text, voice))
            return text.encode(), False

        c._synthesize = render
        c._play_current = self.audio.append

    async def drive(self, n):
        q = asyncio.Queue()
        handler = self.c._make_handler(q)
        for i in range(n):
            handler(SimpleNamespace(user=str(i), message=f"Тест{i} 🌍"))
        q.put_nowait(None)
        return await self.c._worker(q, VOICE, asyncio.Event())

    async def test_order_and_bound(self):
        self.c.options = StreamOptions(depth=3)

        def player(audio):
            self.audio.append(audio)
            time.sleep(0.005)

        self.c._play_current = player
        self.assertEqual(await self.drive(100), 100)
        self.assertEqual(
            self.audio, [prepare_silero_speech(f"Тест{i}", VOICE).encode() for i in range(100)]
        )
        self.assertEqual(len(self.calls), 100)
        counts = [
            k.kwargs["ready_count"]
            for k in self.c._log.log.call_args_list
            if k.args[0] == "stream_timing"
        ]
        self.assertLessEqual(max(counts), 3)
        self.assertGreater(max(counts), 0)

    async def test_thousand(self):
        self.assertEqual(await self.drive(1000), 1000)
        self.assertEqual(len(set(self.audio)), 1000)
        self.assertFalse(self.c.pending_messages)
        self.assertFalse(self.c._received)

    async def test_skip_and_pause(self):
        def play(audio):
            self.audio.append(audio)
            if len(self.audio) == 1:
                time.sleep(0.03)
                self.c.pause()
                self.c.skip()
                threading.Timer(0.04, self.c.resume).start()

        self.c._play_current = play
        self.assertEqual(await self.drive(3), 2)
        self.assertEqual(
            self.audio, [text.encode() for text in ("Тест ноль", "Тест один", "Тест два")]
        )
        self.assertEqual([m.user for m in self.c.played_history], ["1", "2"])

    async def test_clear(self):
        def play(audio):
            time.sleep(0.02)
            self.c.clear()

        self.c._play_current = play
        self.assertEqual(await self.drive(5), 1)

    async def test_voice_change_discards_ready(self):
        def play(audio):
            if not self.audio:
                time.sleep(0.05)
                self.c.request_voice("silero_ru_aidar")
            self.audio.append(audio)

        self.c._play_current = play
        self.assertEqual(await self.drive(2), 2)
        self.assertEqual(self.calls[-1], ("Тест один", "silero_ru_aidar"))
        self.assertIn(("Тест один", VOICE), self.calls)

    async def test_change_speed(self):
        def play(audio):
            if not self.audio:
                time.sleep(0.04)
                with patch(
                    "lindoma.core.runtime.save_voice_tuning",
                    return_value=SimpleNamespace(speed=1.5, volume=0.5),
                ):
                    self.c.set_voice_tuning(VOICE, 0.5, 1.5)
            self.audio.append(audio)

        self.c._play_current = play
        self.assertEqual(await self.drive(2), 2)
        self.assertEqual(len(self.calls), 3)

    async def test_stale(self):
        self.c._filter.settings.max_message_age_s = 0.06
        self.c._play_current = lambda wav: time.sleep(0.09)
        self.assertEqual(await self.drive(3), 1)

    async def test_serial_and_gap(self):
        self.c.options = StreamOptions(depth=0, gap_ms=50)
        start = time.perf_counter()
        self.assertEqual(await self.drive(2), 2)
        self.assertGreaterEqual(time.perf_counter() - start, 0.049)

    async def test_recover_once(self):
        self.c._synthesize = Mock(
            side_effect=[SileroWorkerError(), (b"a", False), SileroTextError(), (b"b", False)]
        )
        self.assertEqual(await self.drive(3), 2)
        self.assertEqual(self.audio, [b"a", b"b"])
        self.assertEqual(self.c._synthesize.call_count, 4)
        self.c._engines["silero"].cancel.assert_called_once()

    async def test_disabled_retry(self):
        self.c.options = StreamOptions(recover=False)
        self.c._synthesize = Mock(side_effect=SileroWorkerError())
        self.assertEqual(await self.drive(1), 0)
        self.assertEqual(self.c._synthesize.call_count, 1)

    async def test_stop(self):
        def play(audio):
            self.c._thread_stop.set()
            self.audio.append(audio)

        self.c._play_current = play
        self.assertEqual(await self.drive(3), 1)

    async def test_telemetry(self):
        def play(audio):
            self.c._first_block()

        self.c._play_current = play
        await self.drive(2)
        fields = self.c._log.log.call_args_list[-1].kwargs
        data = _safe_event(dict(fields, event="stream_timing", text="secret", channel="secret"))
        self.assertNotIn("secret", str(data))
        for name in ("gap_ms", "queue_wait_ms", "synthesis_ms", "first_write_ms", "latency_ms"):
            self.assertIn(name, data)


class Integration(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "settings.json"
            p.write_text('{"theme":"blue"}')
            with patch(
                "lindoma.core.stream_buffer.current", return_value=SimpleNamespace(settings_file=p)
            ):
                opt = StreamOptions(3, 120, False, True, False)
                opt.save()
                self.assertEqual(StreamOptions.load(), opt)
                self.assertEqual(json.loads(p.read_text())["theme"], "blue")

    def test_real_worker_loop_and_shared_process(self):
        # Exercise the shipped framing/worker loop in an isolated Python child.
        script = """
import io, wave, sys
sys.path.append(sys.argv.pop(1))
import silero_worker as w
w._load=lambda *a:(1,2,3)
def render(model,torch,request,*a):
 if request['text']=='bad': raise ValueError()
 b=io.BytesIO()
 with wave.open(b,'wb') as wav:
  wav.setparams((1,2,24000,0,'NONE','not compressed'))
  wav.writeframes(bytes([1,0]))
 return b.getvalue()
w._synthesize=render
sys.exit(w.main())
"""
        engine = SileroEngine()
        self.addCleanup(engine.close)
        self.enterContext(
            patch.object(
                engine, "ensure_voice", return_value=SimpleNamespace(device="cpu", threads=2)
            )
        )
        self.enterContext(patch("lindoma.core.logger.get_event_logger"))
        cmd = self.enterContext(
            patch.object(
                engine,
                "_command",
                return_value=[
                    sys.executable,
                    "-I",
                    "-u",
                    "-c",
                    script,
                    str(Path(silero_worker.__file__).parent),
                    "mock",
                    "digest",
                    "1",
                    "2",
                ],
            )
        )
        self.assertTrue(engine.prepare(VOICE))
        process = engine._session.process
        c = SimpleModeController()
        c.set_voice_registry(SimpleNamespace(_get_engine=lambda name: engine))
        c._engine_name, c._voice_id = "silero", VOICE
        c.options = StreamOptions()
        with self.assertRaises(SileroTextError):
            c._render_stream("bad", VOICE)
        self.assertTrue(c._render_stream("ok", VOICE)[0].startswith(b"RIFF"))
        self.assertIs(process, engine._session.process)
        cmd.assert_called_once()
        c.shutdown_voice()
        self.assertIsNone(engine._session.process)


class Panel(unittest.TestCase):
    def test_save_reload_and_actions(self):
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Qt unavailable")
        from lindoma.ui.performance_settings import PerformanceSettingsPanel
        from lindoma.ui.preview_controller import preview_controller

        app = QApplication.instance() or QApplication([])
        c = SimpleNamespace(
            running=True, _voice_id=VOICE, _model_revision=0, warm_voice=Mock(return_value=True)
        )
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(
                preview_controller(), "workspace", return_value=SimpleNamespace(controller=c)
            ),
            patch(
                "lindoma.core.stream_buffer.current",
                return_value=SimpleNamespace(settings_file=Path(d) / "settings.json"),
            ),
        ):
            panel = PerformanceSettingsPanel()
            panel.depth.setValue(2)
            panel.gap.setValue(80)
            panel.flags["prewarm"].setChecked(False)
            panel.save_stream.click()
            self.assertEqual(StreamOptions.load(), StreamOptions(2, 80, False))
            self.assertEqual(c.options, StreamOptions.load())
            panel.restart.click()
            c.warm_voice.assert_called_once_with(VOICE, restart=True, unload=False)
            panel.unload.click()
            c.warm_voice.assert_called_with(VOICE, restart=False, unload=True)
            panel.close()
