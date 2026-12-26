import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lindoma.core.settings_store import read_settings, update_settings
from lindoma.plugins import audio
from lindoma.plugins import voice_library as lib


class LibraryTests(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "settings.json"
        self.path = path
        for module in (lib, audio):
            self.enterContext(
                patch.object(module, "current", lambda: SimpleNamespace(settings_file=path))
            )
        self.p = lib.RvcVoiceProfile("Голос", "voice_1")

    def test_roundtrip(self):
        update_settings(self.path, lambda d: d.update({"other": 42}))
        lib.save_profile(replace(self.p, name="  Голос   "))
        lib.save_profile(replace(self.p, host="::1"))
        self.assertEqual(len(lib.list_profiles()), 2)
        self.assertEqual(lib.list_profiles()[0], self.p)
        lib.delete_profile(self.p)
        self.assertEqual(lib.list_profiles(), [replace(self.p, host="::1")])
        self.assertEqual(read_settings(self.path)["other"], 42)

    def test_select_guards(self):
        lib.save_profile(self.p)
        with self.assertRaisesRegex(audio.PluginError, "disabled"):
            lib.select_profile(self.p)
        s = audio.AudioPluginSettings(enabled=True, model_id="other", live_enabled=True, port=8001)
        audio.save_plugin_settings(s)
        with self.assertRaisesRegex(audio.PluginError, "endpoint"):
            lib.select_profile(self.p)
        s = replace(s, port=8000)
        audio.save_plugin_settings(s)
        with self.assertRaisesRegex(audio.PluginError, "not_found"):
            lib.select_profile(replace(self.p, model_id="unknown"))
        lib.select_profile(self.p)
        self.assertEqual(audio.read_plugin_settings(), replace(s, model_id="voice_1"))

    def test_data_only(self):
        for attr, value in (
            ("name", "<b>x</b>"),
            ("name", "A\nB"),
            ("name", "a" * 65),
            ("name", "x\u202ey"),
            ("model_id", "/tmp/x.pth"),
            ("host", "localhost"),
            ("port", False),
        ):
            with self.subTest(attr=attr), self.assertRaises(audio.PluginError):
                lib.save_profile(replace(self.p, **{attr: value}))
        self.assertEqual(lib.list_profiles(), [])

    def test_limit_and_rename(self):
        with patch.object(lib, "_LIMIT", 1):
            lib.save_profile(self.p)
            renamed = replace(self.p, name="Новый")
            lib.save_profile(renamed)
            with self.assertRaisesRegex(audio.PluginError, "full"):
                lib.save_profile(replace(self.p, model_id="second"))
            with self.assertRaisesRegex(audio.PluginError, "not_found"):
                lib.delete_profile(self.p)
            self.assertEqual(lib.list_profiles(), [renamed])
