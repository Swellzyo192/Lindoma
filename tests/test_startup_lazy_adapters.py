"""Fresh interpreter regression: pure utilities must not initialize audio runtimes."""

import os
import subprocess
import sys
import unittest
from pathlib import Path


class StartupImportsTest(unittest.TestCase):
    def test_lightweight_submodule_and_public_names(self):
        src = str(Path(__file__).resolve().parents[1] / "src")
        code = """
import sys
import lindoma.tts as t
from lindoma.tts import BaseEngine, TTSEngine
from lindoma.tts._base_types import BaseEngine as original
assert original is BaseEngine and 'VoiceSource' in dir(t)
from lindoma.tts import audio_utils
assert audio_utils.apply_volume is t._apply_volume
assert 'InstanceManager' in t.__all__
assert not any(m in sys.modules for m in ['numpy','soundfile','fastapi','uvicorn','lindoma.tts.instance','lindoma.tts.edge_engine'])
"""
        subprocess.run(
            [sys.executable, "-c", code],
            env={**os.environ, "PYTHONPATH": src},
            check=True,
            timeout=10,
        )
