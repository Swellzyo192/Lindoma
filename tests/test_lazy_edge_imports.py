"""Offline startup should not initialize optional Edge network/audio modules."""
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]


def test_local_runtime_and_seed_do_not_import_network_or_mp3_packages():
    code = """
import importlib.abc, sys, tempfile
class NoCloud(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.partition(".")[0] in ("aiohttp", "edge_tts", "soundfile"):
            raise AssertionError("Unexpected startup import: " + fullname)
sys.meta_path.insert(0, NoCloud())
from lindoma.core.runtime import SimpleModeController
from lindoma.tts.edge_engine import EdgeTTSEngine
from lindoma.voices.registry import VoiceRegistry
with tempfile.TemporaryDirectory() as work:
    registry = VoiceRegistry(cache_dir=work)
    engine = EdgeTTSEngine(cache_dir=work)
    assert registry._local_edge_voices(engine)
    controller = SimpleModeController()
    assert controller is not None
"""
    result = subprocess.run([sys.executable, "-c", code],
                            env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr


class EdgeServiceContract(unittest.TestCase):
    def test_vendor_failures_still_use_local_fallback(self):
        from aiohttp import ClientError
        from edge_tts.exceptions import EdgeTTSException
        from lindoma.core.runtime import synthesize_with_fallback
        from lindoma.tts.edge_engine import EdgeTTSEngine

        edge = EdgeTTSEngine()
        backup = Mock()
        backup.speak.return_value = b"synthetic audio"
        for error in (ClientError, EdgeTTSException):
            with self.subTest(error=error.__name__):
                backup.reset_mock()
                fake = AsyncMock(side_effect=error("fixture only"))
                with patch.object(edge, "_stream_mp3", fake), patch(
                        "lindoma.core.privacy.require_network"):
                    result = synthesize_with_fallback(edge, backup, "Тест", "ru-RU-SvetlanaNeural")
                self.assertEqual(result, (b"synthetic audio", True))
                fake.assert_awaited_once()
                backup.speak.assert_called_once()

    def test_offline_policy_blocks_before_the_vendor_call(self):
        from lindoma.tts.edge_engine import EdgeTTSEngine

        edge = EdgeTTSEngine()
        with patch("lindoma.core.privacy.require_network", side_effect=PermissionError), patch.object(
                edge, "_stream_mp3", AsyncMock()) as stream:
            with self.assertRaises(PermissionError):
                edge.speak("fixture", "ru-RU-SvetlanaNeural")
            stream.assert_not_awaited()
