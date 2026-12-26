"""Stage/publish and separate receipts with fixture bytes; not a native GPU test."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lindoma.tts import silero_assets as a
from lindoma.tts import silero_cuda_assets as gpu


class CudaInstallPolicy(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cache = self.base / "cache"
        self.enterContext(patch.object(Path, "home", return_value=self.base / "profile"))
        self.enterContext(patch.object(a, "_install_target", return_value="windows"))
        self.enterContext(patch.object(a.platform, "machine", return_value="AMD64"))

        def fixture(url, destination, **opts):
            destination.write_bytes(b"fixture")

        self.fetch = self.enterContext(patch.object(a, "stream_artifact", side_effect=fixture))
        self.wheel = self.enterContext(patch.object(gpu, "validate_cuda_wheel"))
        self.space = self.enterContext(patch.object(gpu, "require_cuda_space"))

        def unpack(_archive, generation, check):
            exe = a._exe(generation)
            exe.parent.mkdir(parents=True, exist_ok=True)
            exe.write_bytes(b"fixture interpreter")

        self.enterContext(patch.object(a, "_unpack_python", side_effect=unpack))
        self.run = self.enterContext(patch.object(a, "_run"))

    def test_exact_cuda_pin_only_staged_into_separate_generation(self):
        path = a.install_cuda(self.cache, accept_license=True)
        self.assertEqual(path.read_bytes(), b"fixture")
        self.space.assert_called_once()
        self.wheel.assert_called_once()
        wheels = [c for c in self.fetch.call_args_list if c.args[0] == gpu.CUDA_WHEEL["url"]]
        self.assertEqual(len(wheels), 1)
        opts = wheels[0].kwargs
        self.assertEqual(opts["max_bytes"], gpu.CUDA_WHEEL["size"])
        self.assertEqual(opts["expected_sha256"], gpu.CUDA_WHEEL["sha256"])
        self.assertEqual(opts["expected_size"], gpu.CUDA_WHEEL["size"])
        self.assertTrue(opts["pinned_runtime_transfer"])
        commands = [c.args[0] for c in self.run.call_args_list]
        self.assertEqual(len(commands), 3)
        self.assertIn("--no-index", commands[0])
        self.assertIn("--require-hashes", commands[0])
        self.assertEqual(commands[1][-1], "check")
        self.assertEqual(commands[2][-2:], ["--probe-cuda", "aidar"])
        self.assertTrue(a.has_runtime_receipt(self.cache, None, device="cuda"))
        self.assertFalse(a.has_runtime_receipt(self.cache, None, device="cpu"))
        self.assertTrue(a.verified_python(self.cache, device="cuda").is_file())
        with self.assertRaises(ValueError):
            a.verified_python(self.cache)

    def test_incompatible_gpu_never_publishes_model_or_runtime(self):
        self.cache.mkdir()
        original = a.model_path(self.cache)
        original.write_bytes(b"existing-original")
        self.run.side_effect = [None, None, RuntimeError("GPU fixture unavailable")]
        with self.assertRaisesRegex(RuntimeError, "GPU fixture"):
            a.install_cuda(self.cache, accept_license=True)
        self.assertEqual(original.read_bytes(), b"existing-original")
        self.assertFalse(a.has_runtime_receipt(self.cache, None, device="cuda"))
        self.assertFalse(a.has_runtime_receipt(self.cache, None, device="cpu"))

    def test_unsupported_target_and_absent_consent_no_network(self):
        with self.assertRaises(ValueError):
            a.install_cuda(self.cache)
        with (
            patch.object(a, "_install_target", return_value="linux"),
            self.assertRaises(ValueError),
        ):
            a.install_cuda(self.cache, accept_license=True)
        self.fetch.assert_not_called()
        self.run.assert_not_called()
