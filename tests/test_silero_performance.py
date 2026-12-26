"""Private-worker CPU policy tests, with no ML install or hardware probing."""

import hashlib
import io
import os
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lindoma.tts import silero_worker as worker
from lindoma.tts.silero_engine import CIS_VOICE_IDS, SILERO_VOICE_IDS, SileroEngine, _worker_env


class SileroPerformance(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.e = SileroEngine(self.base)
        self.addCleanup(self.e.cancel)
        self.enterContext(patch.object(self.e, "is_ready", return_value=True))

    def test_child_gets_only_bounded_host_threads_and_no_gpu(self):
        with patch.dict(
            os.environ,
            {
                "LINDOMA_SILERO_CPU_THREADS": "10000",
                "CUDA_VISIBLE_DEVICES": "7",
                "OMP_NUM_THREADS": "90",
            },
        ):
            env = _worker_env(2)
            self.assertEqual(
                [
                    env[k]
                    for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "LINDOMA_SILERO_CPU_THREADS")
                ],
                ["2"] * 3,
            )
            self.assertEqual(env["CUDA_VISIBLE_DEVICES"], "")
        for value in (0, -1, 17, True, "1"):
            with self.assertRaises(ValueError):
                _worker_env(value)
        with patch.dict(os.environ, {"LINDOMA_SILERO_CPU_THREADS": "bad"}):
            with self.assertRaises(ValueError):
                worker._cpu_threads()

    def test_pinned_load_configures_torch_cpu_before_model(self):
        path = self.base / "fixture.pt"
        path.write_bytes(b"fixture")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        torch = Mock()
        torch.device.side_effect = lambda value: value
        model = torch.package.PackageImporter.return_value.load_pickle.return_value
        with (
            patch.dict(sys.modules, torch=torch),
            patch.object(worker, "OFFICIAL_SHA256", digest),
            patch.dict(os.environ, {"LINDOMA_SILERO_CPU_THREADS": "2"}),
        ):
            _, _, stream = worker._load(path, digest, 7)
            stream.close()
            torch.set_num_threads.assert_called_once_with(
                min(2, getattr(os, "process_cpu_count", os.cpu_count)() or 1)
            )
            model.to.assert_called_once_with("cpu")

    def test_each_voice_family_uses_only_trusted_cpu_provider(self):
        from lindoma.hardware import performance

        plan = SimpleNamespace(device="cpu", threads=2)
        with patch.object(performance, "resolve", return_value=plan) as resolve:
            for vid, engine in ((SILERO_VOICE_IDS[0], "silero"), (CIS_VOICE_IDS[0], "silero_cis")):
                self.assertIs(self.e.ensure_voice(vid), plan)
                resolve.assert_called_with(engine, available=("cpu",), settings=None)
        with (
            patch.object(performance, "resolve", side_effect=RuntimeError("unavailable")),
            patch("subprocess.Popen") as popen,
        ):
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                self.e.speak("Тест", SILERO_VOICE_IDS[0])
            popen.assert_not_called()

    def test_threads_change_restarts_worker_not_every_phrase(self):
        script = self.base / "worker.py"
        script.write_text(
            "import io,os,struct,sys,wave\n"
            "while True:\n"
            " h=sys.stdin.buffer.read(4)\n"
            " if not h: break\n"
            " req=sys.stdin.buffer.read(struct.unpack('>I',h)[0]);o=io.BytesIO()\n"
            " with wave.open(o,'wb') as w:\n"
            "  w.setparams((1,2,24000,0,'NONE','not compressed'));w.writeframes(struct.pack('<h',int(os.environ['LINDOMA_SILERO_CPU_THREADS'])))\n"
            " b=o.getvalue();sys.stdout.buffer.write(struct.pack('>BI',0,len(b))+b);sys.stdout.buffer.flush()\n",
            encoding="utf-8",
        )
        selected = SimpleNamespace(device="cpu", threads=1)
        with (
            patch.object(self.e, "_plan", return_value=selected),
            patch.object(
                self.e, "_command", return_value=[sys.executable, "-I", "-u", str(script)]
            ),
        ):

            def speak():
                with wave.open(io.BytesIO(self.e.speak("Проверка", SILERO_VOICE_IDS[0]))) as w:
                    return struct.unpack("<h", w.readframes(1))[0]

            self.assertEqual(speak(), 1)
            first = self.e._session.process
            self.assertEqual(speak(), 1)
            self.assertIs(first, self.e._session.process)
            selected.threads = 2
            self.assertEqual(speak(), 2)
            self.assertIsNotNone(first.poll())
            self.assertIsNot(first, self.e._session.process)

    def test_auto_fails_probe_before_payload_then_reuses_warm_cpu(self):
        from lindoma.hardware.performance import PerformanceUnavailable

        script = self.base / "backend.py"
        script.write_text(
            "import io,os,struct,sys,wave\n"
            "if sys.argv[1]=='cuda':\n"
            " open(sys.argv[2],'ab').write(b'g');sys.stdout.buffer.write(b'FAIL');sys.stdout.buffer.flush()\n"
            " assert not sys.stdin.buffer.read(1);sys.exit(1)\n"
            "while True:\n"
            " h=sys.stdin.buffer.read(4)\n"
            " if not h: break\n"
            " req=sys.stdin.buffer.read(struct.unpack('>I',h)[0]);o=io.BytesIO()\n"
            " with wave.open(o,'wb') as w:\n"
            "  w.setparams((1,2,24000,0,'NONE','not compressed'));w.writeframes(b'xx')\n"
            " b=o.getvalue();sys.stdout.buffer.write(struct.pack('>BI',0,len(b))+b);sys.stdout.buffer.flush()\n"
        )
        ledger = self.base / "starts"

        def command(voice_id=None, device="cpu", **kw):
            return [sys.executable, "-I", "-u", str(script), device, str(ledger)]

        self.enterContext(patch.object(self.e, "_command", side_effect=command))
        self.enterContext(patch.object(self.e, "_installed_for", return_value=True))
        self.assertTrue(self.e.speak("fixture", SILERO_VOICE_IDS[0]).startswith(b"RIFF"))
        p = self.e._session.process
        self.assertEqual(self.e.supported_devices(), ("cpu",))
        self.assertTrue(self.e.speak("fixture2", SILERO_VOICE_IDS[0]).startswith(b"RIFF"))
        self.assertIs(p, self.e._session.process)
        self.assertEqual(ledger.read_bytes(), b"g")
        with (
            patch(
                "lindoma.hardware.performance.read_settings",
                return_value={"performance": {"silero": {"mode": "cuda"}}},
            ),
            self.assertRaises(PerformanceUnavailable),
        ):
            self.e.speak("fixture3", SILERO_VOICE_IDS[0])
        self.assertEqual(ledger.read_bytes(), b"g")

    def test_mandatory_cuda_runtime_never_falls_back_during_synthesis(self):
        # A passed startup handshake followed by model failure must not
        # replay the original chat on CPU or any other backend.
        script = self.base / "backend.py"
        script.write_text(
            "import sys,struct\nsys.stdout.buffer.write(b'SCG1');sys.stdout.buffer.flush()\nh=sys.stdin.buffer.read(4);sys.stdin.buffer.read(struct.unpack('>I',h)[0]);sys.exit(1)"
        )
        from lindoma.tts.silero_engine import SileroWorkerError

        with (
            patch.object(self.e, "_installed_for", return_value=True),
            patch.object(
                self.e, "_command", return_value=[sys.executable, "-I", "-u", str(script)]
            ) as cmd,
        ):
            with self.assertRaises(SileroWorkerError):
                self.e.speak("fixture4", SILERO_VOICE_IDS[0])
            self.assertEqual(cmd.call_count, 1)
            self.assertEqual(cmd.call_args.kwargs["device"], "cuda")

    def test_event_cancels_gpu_probe_without_cpu_fallback(self):
        import threading
        import time

        from lindoma.tts.silero_engine import SileroWorkerError

        ev = threading.Event()
        script = self.base / "stalled.py"
        script.write_text("import time;time.sleep(30)")
        errors = []

        def action():
            try:
                self.e.speak("never sent", SILERO_VOICE_IDS[0], cancel_event=ev)
            except Exception as exc:
                errors.append(type(exc))

        with (
            patch.object(self.e, "_installed_for", return_value=True),
            patch.object(
                self.e, "_command", return_value=[sys.executable, "-I", str(script)]
            ) as cmd,
        ):
            t = threading.Thread(target=action, daemon=True)
            t.start()
            deadline = time.monotonic() + 2
            while self.e._session.process is None and time.monotonic() < deadline:
                time.sleep(0.005)
            self.assertIsNotNone(self.e._session.process)
            ev.set()
            t.join(1)
            self.assertFalse(t.is_alive())
            self.assertEqual(errors, [SileroWorkerError])
            self.assertIsNone(self.e._session.process)
            self.assertEqual(cmd.call_count, 1)
            self.assertFalse(self.e._failed_cuda)
