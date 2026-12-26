"""Offline-only local kit path, with fixture bytes; no Torch, network or untrusted code."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lindoma.tts import silero_assets as a
from lindoma.tts import silero_offline_kit as k


def sha(data):
    return hashlib.sha256(data).hexdigest()


class OfflineKit(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.kit = self.base / "portable" / "models" / "silero-v56-offline"
        (self.kit / "wheels").mkdir(parents=True)
        self.model = b"fixture-model"
        self.py = b"fixture-runtime"
        self.wheel = b"fixture-wheel"
        self.wheelname = "fixture-1.0-py3-none-any.whl"
        (self.kit / "v5_6_ru.pt").write_bytes(self.model)
        (self.kit / "python.tar.gz").write_bytes(self.py)
        (self.kit / "wheels" / self.wheelname).write_bytes(self.wheel)
        self.lock = {
            "python": {"url": "https://example.invalid/python", "sha256": sha(self.py)},
            "wheels": [
                {
                    "platform": "any",
                    "name": self.wheelname,
                    "url": "https://example.invalid/wheel",
                    "sha256": sha(self.wheel),
                    "size": len(self.wheel),
                }
            ],
        }
        self.cache = self.base / "user-data"
        self.enterContext(patch.object(Path, "home", return_value=self.base / "home"))
        self.enterContext(patch.object(a, "MODEL_SHA256", sha(self.model)))
        self.enterContext(patch.object(a, "_runtime_lock", return_value=self.lock))
        self.enterContext(patch.object(a, "_install_target", return_value="windows"))
        self.enterContext(patch.object(a.platform, "machine", return_value="AMD64"))
        self.enterContext(
            patch.object(a, "stream_artifact", side_effect=AssertionError("network not allowed"))
        )

        def unpack(archive, dest, check):
            self.assertEqual(archive.read_bytes(), self.py)
            self.assertNotIn(self.kit, archive.parents)
            exe = a._exe(dest)
            exe.parent.mkdir(parents=True, exist_ok=True)
            exe.write_bytes(b"fixture-executable")

        self.unpack = self.enterContext(patch.object(a, "_unpack_python", side_effect=unpack))
        self.run = self.enterContext(patch.object(a, "_run"))

    def install(self):
        return a.install(self.cache, accept_license=True, offline_kit=self.kit)

    def test_strict_stage_then_private_activation_and_repair(self):
        original = {p.name: p.read_bytes() for p in self.kit.rglob("*") if p.is_file()}
        self.assertEqual(self.install().read_bytes(), self.model)
        calls = [c.args[0] for c in self.run.call_args_list]
        self.assertEqual(len(calls), 2)
        self.assertIn("--no-index", calls[0])
        self.assertIn("--require-hashes", calls[0])
        self.assertIn(a._SMOKE, calls[1])
        self.assertTrue(all(self.kit not in Path(c[0]).parents for c in calls))
        self.assertTrue(a.verified_python(self.cache).is_file())
        self.assertEqual(
            original, {p.name: p.read_bytes() for p in self.kit.rglob("*") if p.is_file()}
        )
        self.run.reset_mock()
        self.install()
        self.assertEqual(self.run.call_count, 1)  # probe existing receipt; no reinstall
        (self.kit / "python.tar.gz").write_bytes(b"bad")
        with self.assertRaises(k.OfflineKitError):
            self.install()  # even on warm cache
        self.assertEqual(self.run.call_count, 1)

    def test_tampered_or_missing_never_runs_or_publishes(self):
        (self.kit / "wheels" / self.wheelname).write_bytes(b"x" * len(self.wheel))
        with self.assertRaises(k.OfflineKitError):
            self.install()
        self.unpack.assert_not_called()
        self.run.assert_not_called()
        self.assertFalse(a.model_path(self.cache).exists())
        self.assertFalse(a.python_path(self.cache).exists())
        (self.kit / "wheels" / self.wheelname).unlink()
        with self.assertRaises(k.OfflineKitError):
            self.install()
        self.run.assert_not_called()

    def test_smoke_failure_keeps_previous_model(self):
        self.cache.mkdir()
        a.model_path(self.cache).write_bytes(b"untouched")
        self.run.side_effect = [None, RuntimeError("failed smoke")]
        with self.assertRaisesRegex(RuntimeError, "failed smoke"):
            self.install()
        self.assertEqual(a.model_path(self.cache).read_bytes(), b"untouched")
        self.assertFalse(a.python_path(self.cache).exists())

    def test_consent_platform_and_bundled_selector(self):
        with self.assertRaises(ValueError):
            a.install(self.cache, offline_kit=self.kit)
        with (
            patch.object(a, "_install_target", return_value="linux"),
            self.assertRaises(k.OfflineKitPlatformError),
        ):
            self.install()
        up = SimpleNamespace(portable=True, root=self.kit.parents[1])
        self.assertEqual(k.bundled_v56_kit(up), self.kit)
        up.portable = False
        self.assertIsNone(k.bundled_v56_kit(up))
        up.portable = True
        self.kit.rename(self.kit.with_name("missing"))
        self.assertIsNone(k.bundled_v56_kit(up))
        (up.root / "SILERO-V56-OFFLINE").touch()
        self.assertEqual(k.bundled_v56_kit(up), self.kit)
        with (
            patch.object(a, "bundled_v56_kit", return_value=self.kit),
            self.assertRaises(k.OfflineKitError),
        ):
            a.install(self.cache, accept_license=True)

    def test_link_cannot_substitute_a_kit_component(self):
        wheel = self.kit / "wheels" / self.wheelname
        external = self.base / "outside.whl"
        wheel.rename(external)
        try:
            wheel.symlink_to(external)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaises(k.OfflineKitError):
            self.install()
        self.run.assert_not_called()

    def test_cancellation_before_pip(self):
        def stage(code, component):
            if component == "fixture":
                raise InterruptedError

        with self.assertRaises(InterruptedError):
            a.install(self.cache, accept_license=True, offline_kit=self.kit, on_stage=stage)
        self.run.assert_not_called()
        self.assertFalse(a.python_path(self.cache).is_file())
