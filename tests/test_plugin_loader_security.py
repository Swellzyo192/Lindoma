import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lindoma.plugins.base import Plugin, PluginMetadata
from lindoma.plugins.hooks import HookType, call_hooks
from lindoma.plugins.loader import PluginLoader
from lindoma.plugins.registry import PluginRegistry


class TestLegacyPluginBoundary(unittest.TestCase):
    def test_external_manifest_never_imports(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "test"
            p.mkdir()
            (p / "plugin.json").write_text(json.dumps({"id": "evil", "entry_point": "testevil"}))
            (Path(td) / "testevil.py").write_text("raise RuntimeError('must never import')")
            loader = PluginLoader([td])
            self.assertIn("evil", loader.discover())
            with patch("importlib.import_module", side_effect=AssertionError):
                with self.assertRaises(ValueError):
                    loader.load("evil")
                self.assertEqual(loader.load_all(), {})
                with self.assertRaises(ValueError):
                    loader.load("manual", PluginMetadata("manual", "Unsafe", "0", entry_point="os"))
            self.assertNotIn("testevil", sys.modules)

    def test_inert_metadata_only_and_empty_default(self):
        self.assertEqual(PluginLoader().discover(), {})
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "inert"
            p.mkdir()
            r = PluginRegistry([td])
            x = r.load("inert")
            self.assertIs(type(x), Plugin)
            self.assertEqual(x.metadata.entry_point, "")
            r.register_hook("inert", HookType.CUSTOM, lambda c: "trusted")
            self.assertEqual(
                len([s for s in call_hooks(HookType.CUSTOM) if s.plugin_id == "inert"]), 1
            )
            r.remove("inert")
            self.assertEqual(
                len([s for s in call_hooks(HookType.CUSTOM) if s.plugin_id == "inert"]), 0
            )

    def test_untrusted_manifest_bounds(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "huge"
            p.mkdir()
            (p / "plugin.json").write_bytes(b" " * 70000)
            self.assertNotIn("huge", PluginLoader([td]).discover())
