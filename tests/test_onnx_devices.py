"""Contract coverage for CPU-only portable plus strict user-managed GPU routes."""

import sys
import types
import unittest
from unittest.mock import patch

import numpy as np

from lindoma.hardware import onnx_backend as hw
from lindoma.hardware.performance import PerformanceUnavailable, Plan


class Runtime(types.ModuleType):
    class SessionOptions:
        def add_session_config_entry(self, k, v):
            self.strict = (k, v)

    ExecutionMode = types.SimpleNamespace(ORT_SEQUENTIAL=42)

    def __init__(self):
        super().__init__("onnxruntime")
        self.providers = list(hw._EP.values())
        self.sessions = []
        self.force_cpu = False
        self.fail_graph = False

    def get_available_providers(self):
        return self.providers

    def InferenceSession(self, source, sess_options, providers):
        self.sessions.append((source, sess_options, providers))
        gpu = providers[0] != hw._EP["cpu"]
        if gpu and self.fail_graph and source != hw._PROBE:
            raise RuntimeError
        sess = types.SimpleNamespace()
        sess.disable_fallback = lambda: setattr(sess, "disabled", True)
        sess.get_providers = lambda: [hw._EP["cpu"]] if self.force_cpu else providers
        sess.run = lambda names, feed: [feed["x"] @ feed["y"]]
        return sess


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.rt = Runtime()
        self.addCleanup(hw._probed.cache_clear)

    def setup(self, portable=False):
        self.enterContext(patch.dict(sys.modules, {"onnxruntime": self.rt}))
        self.enterContext(
            patch.object(hw, "current", return_value=types.SimpleNamespace(portable=portable))
        )

    def test_portable_never_probes_or_uses_gpu(self):
        self.setup(True)
        self.assertEqual(hw.available_devices(), ("cpu",))
        with self.assertRaises(PerformanceUnavailable):
            hw.create_session(b"m", Plan("cuda", 2, "manual_accelerator"))
        self.assertFalse(self.rt.sessions)

    def test_capture_all_devices_including_directml_and_threads(self):
        self.setup()
        self.assertEqual(hw.available_devices(), ("cpu", "cuda", "directml"))
        for dev in hw._EP:
            session = hw.create_session(b"m", Plan(dev, 3, "manual_accelerator"))
            _, opt, ep = self.rt.sessions[-1]
            self.assertEqual(
                (opt.intra_op_num_threads, opt.inter_op_num_threads, ep), (3, 1, [hw._EP[dev]])
            )
            if dev != "cpu":
                self.assertTrue(session.disabled)
                self.assertEqual(opt.strict, ("session.disable_cpu_ep_fallback", "1"))
            if dev == "directml":
                self.assertFalse(opt.enable_mem_pattern)
                self.assertEqual(opt.execution_mode, 42)

    def test_ep_list_is_not_a_probe_and_no_quiet_manual_fallback(self):
        self.setup()
        self.rt.force_cpu = True
        self.assertEqual(hw.available_devices(), ("cpu",))
        with self.assertRaises(PerformanceUnavailable):
            hw.create_session(b"m", Plan("cuda", 2, "manual_accelerator"))

    def test_auto_can_recover_per_model_only_after_probe(self):
        self.setup()
        self.rt.fail_graph = True
        self.assertNotEqual(
            hw.key(Plan("cuda", 3, "verified_accelerator")),
            hw.key(Plan("cuda", 3, "manual_accelerator")),
        )
        self.assertIn("cuda", hw.available_devices())
        s = hw.create_session(b"m", Plan("cuda", 3, "verified_accelerator"))
        self.assertEqual(s.get_providers(), [hw._EP["cpu"]])
        with self.assertRaises(PerformanceUnavailable):
            hw.create_session(b"m", Plan("cuda", 3, "manual_accelerator"))
