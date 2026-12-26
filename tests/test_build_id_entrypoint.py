"""Portable identity is distinct from app version; mismatched bundle source fails closed."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lindoma import cli


class BuildIdEntryPoint(unittest.TestCase):
    def test_build_id_for_portable_profile(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "BUILD_INFO.json").write_text(
                json.dumps({"version": "0.5.0", "source_sha256": "a" * 64})
            )
            out = io.StringIO()
            with patch.object(cli, "apply_user_paths"), contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(["--portable", d, "--build-id"]), 0)
            self.assertEqual(out.getvalue().strip(), "Lindoma 0.5.0 · aaaaaaaaaaaa")

    def test_mixed_portable_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "python").mkdir()
            (root / "python/python314._pth").write_text("..\\src\n")
            (root / "BUILD_INFO.json").write_text(
                json.dumps({"version": "0.5.0", "source_sha256": "a" * 64})
            )
            err = io.StringIO()
            with patch.object(cli, "apply_user_paths"), contextlib.redirect_stderr(err):
                self.assertEqual(cli.main(["--portable", d, "--build-id"]), 2)
            self.assertIn("active Lindoma source is not from this portable folder", err.getvalue())

    def test_startup_diagnostic_does_not_export_other_strings(self):
        from lindoma.core.diagnostics import _safe_event

        self.assertEqual(
            _safe_event(
                {
                    "event": "startup_stage",
                    "stage": "gui_import",
                    "duration_ms": 42,
                    "path": "secret",
                }
            ),
            {"event": "startup_stage", "stage": "gui_import", "duration_ms": 42},
        )
        self.assertNotIn("stage", _safe_event({"event": "startup_stage", "stage": "private"}))
