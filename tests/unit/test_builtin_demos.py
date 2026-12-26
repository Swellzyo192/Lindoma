import hashlib
import io
import json
import tempfile
import threading
import unittest
import wave
from importlib.resources import files
from pathlib import Path
from unittest.mock import patch

from lindoma.voices import builtin_demos as d


class BuiltinDemos(unittest.TestCase):
    def test_inventory_and_real_offline_without_backend_or_network(self):
        rows = d._index()
        self.assertEqual(len(rows), 27)
        data = json.loads(files("lindoma.voices").joinpath("voice_index.json").read_text())
        self.assertTrue(set(rows) <= {(r["engine"], r["voice_id"]) for r in data})
        self.assertIsNone(d.lookup("piper", "../../af_heart"))
        with (
            tempfile.TemporaryDirectory() as t,
            patch.object(d, "stream_artifact", side_effect=AssertionError),
        ):
            a = d.read_demo(rows["kokoro", "af_heart"], Path(t))
            self.assertTrue(d._verified(a, rows["kokoro", "af_heart"]))
            with wave.open(io.BytesIO(a)) as w:
                self.assertEqual(
                    (w.getnchannels(), w.getframerate(), w.getsampwidth()), (1, 24000, 2)
                )
                self.assertGreater(w.getnframes(), 48000)
                self.assertGreater(len(set(w.readframes(w.getnframes()))), 100)
            self.assertEqual(list(Path(t).iterdir()), [])

    def test_remote_versions(self):
        for (engine, name), demo in d._index().items():
            if demo.mode == "remote":
                self.assertRegex(
                    demo.source,
                    r"^https://huggingface\.co/(rhasspy/piper-voices|litert-community/Kokoro-82M|zaakirio/kokoro-ru)/resolve/[0-9a-f]{40}/",
                )
                self.assertLess(demo.size, d.MAX_BYTES)
                self.assertRegex(demo.sha256, "^[a-f0-9]{64}$")

    def test_remote_cache_cancel_repair(self):
        b = b"x" * 80
        demo = d.Demo(
            "remote", hashlib.sha256(b).hexdigest(), len(b), "https://huggingface.co/demo"
        )

        def fetch(url, part, **kwargs):
            self.assertEqual(kwargs["expected_sha256"], demo.sha256)
            self.assertEqual(kwargs["expected_size"], len(b))
            kwargs["check_cancelled"]()
            part.write_bytes(b)

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(d, "_pcm", side_effect=lambda x: x),
            patch.object(d, "stream_artifact", side_effect=fetch) as net,
        ):
            p = Path(tmp)
            self.assertEqual(d.read_demo(demo, p), b)
            self.assertEqual(d.read_demo(demo, p), b)
            self.assertEqual(net.call_count, 1)
            next(p.iterdir()).write_bytes(b"y" * 80)
            self.assertEqual(d.read_demo(demo, p), b)
            self.assertEqual(net.call_count, 2)
            stop = threading.Event()
            stop.set()
            with self.assertRaises(InterruptedError):
                d.read_demo(demo, p, stop)
            self.assertEqual(net.call_count, 2)
