import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lindoma.hardware import performance as p


class PerformancePolicyTests(unittest.TestCase):
    def setUp(self):
        self.hw = p.Hardware(12, 6, 16, "NVIDIA example", 8)

    def test_device_presence_is_not_verification_and_no_cloud_fallback(self):
        for engine in ("piper", "kokoro", "silero", "silero_cis"):
            result = p.resolve(engine, hardware=self.hw, settings={})
            self.assertEqual((result.device, result.threads), ("cpu", 4))
            self.assertEqual(
                p.resolve(engine, available=("cuda",), hardware=self.hw, settings={}).device, "cuda"
            )
            with self.assertRaises(p.PerformanceUnavailable):
                p.resolve(
                    engine,
                    available=("CUDAExecutionProvider",),
                    hardware=self.hw,
                    settings={"performance": {engine: {"mode": "cuda"}}},
                )

    def test_stale_manual_backend_never_changes_engine_or_device(self):
        for engine, mode in (("silero", "directml"), ("kokoro", "cloud"), ("edge", "cuda")):
            with self.assertRaises(p.PerformanceUnavailable):
                p.resolve(
                    engine, hardware=self.hw, settings={"performance": {engine: {"mode": mode}}}
                )

    def test_cpu_budget_and_fixed_edge(self):
        self.assertEqual(p.resolve("kokoro", hardware=p.Hardware(1), settings={}).threads, 1)
        self.assertEqual(p.resolve("piper", hardware=p.Hardware(8, 4, 3.5), settings={}).threads, 2)
        prefs = {"performance": {"silero": {"mode": "cpu", "threads": 12}}}
        x = p.resolve("silero", available=("cuda",), hardware=p.Hardware(2), settings=prefs)
        self.assertEqual((x.threads, x.device), (2, "cpu"))
        self.assertEqual(p.resolve("edge", settings=prefs).device, "cloud")
        self.assertEqual(p.modes_for("edge"), ("cloud",))

    def test_atomic_save_retains_other_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "s.json"
            f.write_text(
                json.dumps(
                    {
                        "other": 3,
                        "performance": {"piper": {"unknown": 1}, "edge": {"mode": "cloud"}},
                    }
                )
            )
            p.save_preference("piper", "cpu", 7, path=f)
            raw = json.loads(f.read_text())
            self.assertEqual(raw["other"], 3)
            self.assertEqual(raw["performance"]["piper"]["unknown"], 1)
            self.assertEqual(p.get_preference("piper", raw), p.Preference("cpu", 7))
            for bad in (-1, 17, True, 0.2):
                with self.assertRaises(ValueError):
                    p.save_preference("piper", "cpu", bad, path=f)
            with self.assertRaises(ValueError):
                p.save_preference("edge", "cpu", 1, path=f)

    # Same Windows-host divergence: with no trusted smi, gpu_label falls back
    # to real EnumDisplayDevices adapters on Windows, so it is never None here.
    @unittest.skipIf(__import__("os").name == "nt", "adapter fallback exists only on Windows hosts")
    def test_local_inventory_is_not_engine_eligibility(self):
        with (
            patch.object(p, "_cpu", return_value=p.Hardware(8, 4, 15.8)),
            patch.object(p, "_cpu_name", return_value="test CPU"),
            patch.object(p, "_trusted_smi", return_value=Path("/usr/bin/nvidia-smi")),
            patch.object(p, "_smi_output", return_value=b"NVIDIA Example, 8192\n"),
        ):
            hw = p.detect_hardware()
            self.assertEqual(
                (hw.gpu_label, hw.vram_gib, hw.cpu_label), ("NVIDIA Example", 8, "test CPU")
            )
            self.assertEqual(p.resolve("silero", hardware=hw, settings={}).device, "cpu")
        with (
            patch.object(p, "_cpu", return_value=self.hw),
            patch.object(p, "_cpu_name"),
            patch.object(p, "_trusted_smi", return_value=None),
            patch.object(p, "_smi_output", side_effect=AssertionError),
        ):
            self.assertIsNone(p.detect_hardware().gpu_label)

    def test_windows_amd_intel_inventory_is_informational(self):
        names = ("Intel Iris Xe Graphics", "AMD Radeon test")
        with (
            patch.object(p, "_cpu", return_value=self.hw),
            patch.object(p, "_cpu_name", return_value="test"),
            patch.object(p, "_trusted_smi", return_value=None),
            patch.object(p, "_windows_display_names", return_value=names),
        ):
            hw = p.detect_hardware()
            self.assertEqual(hw.display_adapters, names)
            self.assertEqual(hw.gpu_label, names[0])
            self.assertIsNone(hw.vram_gib)
            self.assertEqual(p.resolve("kokoro", hardware=hw, settings={}).device, "cpu")

    def test_driver_version_combined_with_windows_display_devices(self):
        with (
            patch.object(p, "_cpu", return_value=self.hw),
            patch.object(p, "_cpu_name"),
            patch.object(p, "_trusted_smi", return_value=Path("/usr/bin/nvidia-smi")),
            patch.object(p, "_windows_display_names", return_value=("Intel UHD", "NVIDIA RTX")),
            patch.object(p, "_smi_output", return_value=b"NVIDIA RTX, 16384, 590.11"),
        ):
            hw = p.detect_hardware()
            self.assertEqual(
                (hw.gpu_label, hw.vram_gib, hw.driver_version), ("NVIDIA RTX", 16, "590.11")
            )
            self.assertEqual(hw.display_adapters, ("Intel UHD", "NVIDIA RTX"))
            self.assertEqual(p.resolve("silero", hardware=hw, settings={}).device, "cpu")

    # On Windows detect_hardware legitimately falls back to EnumDisplayDevices
    # adapters, so gpu_label is never None regardless of malformed smi output;
    # the None expectation only holds where _windows_display_names() returns ().
    @unittest.skipIf(__import__("os").name == "nt", "adapter fallback exists only on Windows hosts")
    def test_host_snapshot_bad_gpu_output(self):
        for malformed in (b"<b>GPU</b>, 200", b"NVIDIA, NaN", b"line\nGPU, 20"):
            with (
                patch.object(p, "_cpu", return_value=self.hw),
                patch.object(p, "_cpu_name"),
                patch.object(p, "_trusted_smi", return_value=Path("/usr/bin/nvidia-smi")),
                patch.object(p, "_smi_output", return_value=malformed),
            ):
                self.assertIsNone(p.detect_hardware().gpu_label)
