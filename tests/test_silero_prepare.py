"""Protocol-level tests: real isolated child pipes, no ML/network/audio device."""

import io
import json
import struct
import sys
import threading
import time
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lindoma.tts.silero_engine import (
    CIS_VOICE_IDS,
    SILERO_VOICE_IDS,
    SileroEngine,
    SileroWorkerError,
)

SCRIPT = """import io,json,struct,sys,time,wave
if sys.argv[1]=="cuda":
 sys.stdout.buffer.write(b"SCG1");sys.stdout.buffer.flush()
while True:
 h=sys.stdin.buffer.read(4)
 if len(h)!=4: break
 req=json.loads(sys.stdin.buffer.read(struct.unpack(">I",h)[0]))
 if sys.argv[1]=="hang": time.sleep(20)
 o=io.BytesIO()
 with wave.open(o,"wb") as w:
  w.setparams((1,2,24000,0,"NONE","not compressed"))
  w.writeframes(struct.pack("<h",0 if sys.argv[1]=="silent" else 1))
 b=o.getvalue();sys.stdout.buffer.write(struct.pack(">BI",0,len(b))+b);sys.stdout.buffer.flush()
"""


class PrepareTest(unittest.TestCase):
    def setUp(self):
        self.engine = SileroEngine()
        self.addCleanup(self.engine.close)
        self.plan = SimpleNamespace(device="cpu", threads=2)
        self.enterContext(patch.object(self.engine, "ensure_voice", return_value=self.plan))
        self.mode = "cpu"
        self.cmd = self.enterContext(
            patch.object(
                self.engine,
                "_command",
                side_effect=lambda *a, **kw: [sys.executable, "-I", "-u", "-c", SCRIPT, self.mode],
            )
        )
        self.logger = self.enterContext(patch("lindoma.core.logger.get_event_logger")).return_value
        self.voice = SILERO_VOICE_IDS[0]

    def test_prepare_and_multiple_messages_share_one_process(self):
        with patch.object(self.engine, "_exchange", wraps=self.engine._exchange) as exchange:
            self.assertTrue(self.engine.prepare(self.voice))
            self.assertTrue(self.engine.has_warm_worker)
            self.assertTrue(self.engine.prepare(SILERO_VOICE_IDS[-1]))
            self.assertEqual(exchange.call_count, 1)
            self.assertEqual(json.loads(exchange.call_args.args[1])["text"], "Проверка.")
            self.engine.speak("Private test text", self.voice)
            self.cmd.assert_called_once()
            self.assertNotIn("Private test text", str(self.logger.mock_calls))
            self.assertEqual(
                {call.kwargs["stage"] for call in self.logger.log.call_args_list},
                {"hardware_plan", "integrity", "worker_spawn", "warm_probe", "total"},
            )
            self.plan.threads = 1
            self.assertTrue(self.engine.prepare(self.voice))
            self.assertEqual(self.cmd.call_count, 2)
            self.engine.cancel()
            self.assertFalse(self.engine.has_warm_worker)
            self.engine.prepare(self.voice)
            self.assertEqual(self.cmd.call_count, 3)

    def test_abort_occupied_retry(self):
        self.mode = "hang"
        evt = threading.Event()
        errors = []

        def start():
            try:
                self.engine.prepare(self.voice, cancel_event=evt)
            except SileroWorkerError as exc:
                errors.append(type(exc))

        th = threading.Thread(target=start)
        th.start()
        try:
            until = time.monotonic() + 2
            while self.engine._session.process is None and time.monotonic() < until:
                time.sleep(0.005)
            self.assertFalse(self.engine.prepare(self.voice))
            with self.assertRaises(SileroWorkerError):
                self.engine.speak("busy", self.voice)
            evt.set()
            th.join(2)
            self.assertFalse(th.is_alive())
            self.assertTrue(errors)
            self.assertFalse(self.engine.has_warm_worker)
            self.mode = "cpu"
            self.assertTrue(self.engine.prepare(self.voice))
        finally:
            evt.set()
            th.join(2)

    def test_silent_fails_closed_then_retries(self):
        self.mode = "silent"
        with self.assertRaises(SileroWorkerError):
            self.engine.prepare(self.voice)
        self.assertIsNone(self.engine._session.process)
        self.mode = "cpu"
        self.assertTrue(self.engine.prepare(self.voice))

    def test_cuda_uses_existing_synthetic_handshake_without_second_probe(self):
        self.plan.device = self.mode = "cuda"
        with patch.object(self.engine, "_exchange", side_effect=AssertionError("redundant warmup")):
            self.assertTrue(self.engine.prepare(self.voice))
            self.assertEqual(self.engine.active_compute_device, "cuda")
        self.engine.speak("test", self.voice)
        self.cmd.assert_called_once()

    def test_cis_changes_family_and_respects_frontend(self):
        self.engine.prepare(self.voice)
        with (
            patch(
                "lindoma.tts.accent_config.prepare_cis", return_value=("Пров+ерка.", "premarked")
            ),
            patch.object(self.engine, "_exchange", wraps=self.engine._exchange) as rpc,
        ):
            self.assertTrue(self.engine.prepare(CIS_VOICE_IDS[0]))
            payload = json.loads(rpc.call_args.args[1])
            self.assertEqual(payload["accent_mode"], "premarked")
        self.assertEqual(self.cmd.call_count, 2)
