"""Model/worker supply boundaries; no actual Torch or model download."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lindoma.tts import silero_assets as a
from lindoma.tts import silero_worker as w
from lindoma.tts.accent_config import AccentNotReadyError
from lindoma.tts.silero_engine import (
    CIS_VOICE_IDS,
    SILERO_VOICE_IDS,
    SileroEngine,
    SileroNotReadyError,
)

_VID = CIS_VOICE_IDS[0]


class CisProfiles(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_supply_profile_separation(self):
        self.assertEqual(len(set(w.CIS_SPEAKERS)), 29)
        self.assertTrue(all(v.startswith("silero_cis_ru_") for v in CIS_VOICE_IDS))
        self.assertNotEqual(a._profile_root(self.base, True), a._profile_root(self.base, False))
        self.assertNotEqual(a.model_path(self.base, _VID), a.model_path(self.base))
        lock = a._runtime_lock(True)
        self.assertEqual(lock["wheels"][:-1], a._runtime_lock(False)["wheels"])
        self.assertEqual(lock["wheels"][-1]["size"], 38701152)
        self.assertEqual(a.CIS_BYTES, 91685438)
        with self.assertRaises(ValueError):
            a.model_path(self.base, "silero_cis_ru_missing")
        with self.assertRaises(ValueError):
            a.install(self.base, voice_id=_VID)
        self.assertFalse(any(self.base.iterdir()))

    def test_staged_cis_install_publishes_only_after_probe(self):
        if sys.platform != "linux" or sys.version_info[:2] != (3, 12):
            self.skipTest("Linux 3.12 fixture")
        import venv

        cache = self.base / "cache"
        self.enterContext(patch.object(Path, "home", lambda: self.base / "home"))

        def create(_, target):
            exe = a._exe(target)
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"fixture")

        self.enterContext(patch.object(venv.EnvBuilder, "create", create))
        calls = []

        def fetch(url, dest, **kw):
            calls.append((url, kw["expected_size"], kw["expected_sha256"]))
            dest.write_bytes(b"fixture")

        self.enterContext(patch.object(a, "stream_artifact", fetch))
        models, runtime = [], a._profile_root(cache, True)

        def run(args, *_):
            if "--probe" in args:
                self.assertIn(w.CIS_SHA256, args)
                self.assertEqual(args[-1], "ru_aigul")
                self.assertEqual(Path(args[3]).name, "silero_worker.py")
                if not models:
                    raise RuntimeError("unavailable speaker fixture")

        with patch.object(a, "_run", run):
            with self.assertRaises(RuntimeError):
                a.install(cache, voice_id=_VID, accept_license=True)
            self.assertFalse(a.model_path(cache, _VID).exists())
            self.assertFalse((runtime / "active.txt").exists())
            models.append("ok")
            a.install(cache, voice_id=_VID, accept_license=True)
        self.assertIn((a.CIS_URL, a.CIS_BYTES, a.CIS_SHA256), calls)
        self.assertIn(
            (a._STRESS_WHEEL["url"], a._STRESS_WHEEL["size"], a._STRESS_WHEEL["sha256"]), calls
        )
        self.assertTrue(a.verified_python(cache, _VID).is_file())
        self.assertFalse(a.model_path(cache).exists())
        self.assertFalse(a.python_path(cache).exists())

    def test_worker_rejects_unpinned_before_torch_import(self):
        for digest, size in ((w.CIS_SHA256, w.CIS_BYTES - 1), ("0" * 64, w.CIS_BYTES)):
            with self.assertRaisesRegex(ValueError, "fingerprint"):
                w._load(self.base / "fake", digest, size)

    def test_stress_mark_precedence(self):
        seen = []

        def accent(text):
            seen.append(text)
            return text.replace("замок", "з+амок")

        self.assertEqual(w._accent_text("замок и зам+ок", accent), "з+амок и зам+ок")
        self.assertEqual(seen, ["замок и "])

    def test_urls_handles_hashes_and_marks_survive(self):
        seen = []

        def accent(text):
            seen.append(text)
            return text.replace("вода", "вод+а")

        src = "вода https://сайт.рф/вода @вода #вода www.вода.рф зам+ок вода"
        self.assertEqual(
            w._accent_text(src, accent),
            "вод+а https://сайт.рф/вода @вода #вода www.вода.рф зам+ок вод+а",
        )
        self.assertTrue(all(not any(c in part for c in ("@", "#", "/", "+", ".")) for part in seen))

    def test_cis_processed_budget_and_original_limit(self):
        e = SileroEngine(self.base)
        self.addCleanup(e.close)
        marked = "а" * 1500
        with (
            patch.object(e, "is_ready", return_value=True),
            patch("lindoma.tts.accent_config.prepare_cis", return_value=(marked, "premarked")),
            patch.object(e, "_command", side_effect=RuntimeError("IPC reached")),
        ):
            with self.assertRaisesRegex(RuntimeError, "IPC reached"):
                e.speak("а" * 1000, _VID)
            with self.assertRaises(ValueError):
                e.speak("а" * 1001, _VID)

        class Model:
            speakers = w.CIS_SPEAKERS

        req = {"text": marked, "speaker": w.CIS_SPEAKERS[0], "speed": 1, "accent_mode": "premarked"}
        with self.assertRaises(
            AttributeError
        ):  # validated request reached inference context on sentinel None
            w._synthesize(Model(), None, req, w.CIS_SPEAKERS)
        with self.assertRaises(ValueError):
            w._synthesize(Model(), None, {**req, "text": "а" * 2001}, w.CIS_SPEAKERS)

    def test_readiness_requires_well_formed_private_receipt(self):
        with patch.object(Path, "home", lambda: self.base / "home"):
            cache = self.base / "cache"
            cache.mkdir()
            with a.model_path(cache, _VID).open("wb") as stream:
                stream.truncate(a.CIS_BYTES)
            root = a._profile_root(cache, True)
            name = "runtime-" + "1" * 32
            exe = a._exe(root / name)
            exe.parent.mkdir(parents=True)
            exe.touch()
            (root / "active.txt").write_text(name)
            receipt = root / (name + ".sha256")
            e = SileroEngine(cache)
            self.addCleanup(e.close)
            self.assertFalse(e.is_ready(_VID))
            receipt.write_bytes(b"0" * 64 + b"bad")
            self.assertFalse(e.is_ready(_VID))
            receipt.write_bytes(b"0" * 64)
            self.assertTrue(e.is_ready(_VID))
            with self.assertRaises(ValueError):
                a.verified_python(cache, _VID)

    def test_missing_speaker_or_stress_stops_before_tts(self):
        class Model:
            speakers = [w.CIS_SPEAKERS[0]]

        for speaker, mode in (
            (w.CIS_SPEAKERS[1], "premarked"),
            (w.CIS_SPEAKERS[0], "auto"),
            (w.CIS_SPEAKERS[0], "unknown"),
            ("aidar", "auto"),
        ):
            req = {"text": "Тест", "speaker": speaker, "speed": 1, "accent_mode": mode}
            with self.assertRaises(ValueError):
                w._synthesize(Model(), None, req, w.CIS_SPEAKERS)

    def test_profile_failure_is_not_an_unrequested_fallback(self):
        e = SileroEngine(self.base)
        self.addCleanup(e.close)
        with (
            patch.object(e, "is_ready", return_value=True),
            patch(
                "lindoma.tts.accent_config.prepare_cis",
                side_effect=AccentNotReadyError("sensitive source text"),
            ),
            patch.object(subprocess, "Popen") as start,
        ):
            with self.assertRaises(SileroNotReadyError) as err:
                e.speak("Текст", _VID)
            self.assertNotIn("sensitive", str(err.exception))
            start.assert_not_called()

    def test_real_ipc_switches_model_process(self):
        script = self.base / "worker.py"
        script.write_text(
            "import io,json,struct,sys,wave\n"
            "while True:\n"
            " h=sys.stdin.buffer.read(4)\n"
            " if not h: break\n"
            " req=json.loads(sys.stdin.buffer.read(struct.unpack('>I',h)[0]))\n"
            " if sys.argv[1]=='cis': assert req['speaker']=='ru_aigul' and req['accent_mode']=='premarked' and req['text']=='зам+ок'\n"
            " else: assert req['speaker']=='aidar' and 'accent_mode' not in req\n"
            " out=io.BytesIO()\n"
            " with wave.open(out,'wb') as wav:\n"
            "  wav.setparams((1,2,24000,0,'NONE','not compressed'));wav.writeframes(b'\\x40\\x00'*100)\n"
            " b=out.getvalue();sys.stdout.buffer.write(struct.pack('>BI',0,len(b))+b);sys.stdout.buffer.flush()\n",
            encoding="utf-8",
        )
        e = SileroEngine(self.base)
        self.addCleanup(e.close)
        with (
            patch.object(e, "is_ready", return_value=True),
            patch.object(
                e,
                "_command",
                side_effect=lambda vid=None: [
                    sys.executable,
                    "-I",
                    "-u",
                    str(script),
                    "cis" if vid else "original",
                ],
            ),
            patch(
                "lindoma.tts.accent_config.prepare_cis", return_value=("зам+ок", "premarked")
            ) as prepare,
        ):
            self.assertTrue(e.speak("тест", SILERO_VOICE_IDS[0]).startswith(b"RIFF"))
            first = e._session.process
            self.assertTrue(e.speak("замок", _VID).startswith(b"RIFF"))
            self.assertIsNotNone(first.poll())
            second = e._session.process
            self.assertTrue(e.speak("зам+ок", _VID, accent_mode="premarked").startswith(b"RIFF"))
            self.assertIs(second, e._session.process)
            prepare.assert_called_once_with("замок")
            e.speak("тест", SILERO_VOICE_IDS[0])
            self.assertIsNotNone(second.poll())
