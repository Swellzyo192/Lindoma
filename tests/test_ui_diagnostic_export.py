import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lindoma.core import diagnostics as d


class DiagnosticsSupportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.paths = SimpleNamespace(portable=True, root=self.root, log_dir=self.root)

    def test_build_and_rotation_without_debug_text_or_opaque_identity(self):
        (self.root / "BUILD_INFO.json").write_text(
            json.dumps({"version": "0-PRIVATE", "source_sha256": "a" * 64})
        )
        (self.root / "runtime.log.1").write_text(
            json.dumps(
                {
                    "event": "twitch_account_action",
                    "ts": "2026-01-01T10:00:00.000Z",
                    "action": "verify",
                    "outcome": "error",
                    "error_code": "network",
                    "token": "PRIVATE",
                }
            )
        )
        (self.root / "runtime.log").write_text(
            "\n".join(
                json.dumps(row)
                for row in [
                    {
                        "event": "catalog_install_stage",
                        "package": "silero_cis",
                        "stage": "wheel",
                        "ts": "2026-01-01T10:00:02.500Z",
                        "component": "PRIVATE",
                        "ip": "1.2.3.4",
                    },
                    {
                        "event": "catalog_install_progress",
                        "percent": 24,
                        "downloaded_mb": "PRIVATE",
                    },
                    {
                        "event": "catalog_install_finished",
                        "outcome": ["PRIVATE"],
                        "package": "PRIVATE",
                    },
                    {"event": "PRIVATE", "text": "PRIVATE"},
                ]
            )
        )
        path = self.root / "report.jsonl"
        header = d.export_support_log(self.paths, path)
        report = path.read_text()
        self.assertEqual(json.loads(report.splitlines()[2])["elapsed_ms"], 2500)
        self.assertNotIn("2026-", report)
        self.assertNotIn("PRIVATE", report)
        self.assertNotIn("1.2.3.4", report)
        self.assertEqual(header["records"], 4)
        self.assertEqual(header["build_id"], "a" * 12)
        self.assertEqual(json.loads(report.splitlines()[1])["action"], "verify")
        self.assertEqual(json.loads(report.splitlines()[2])["stage"], "wheel")
        with self.assertRaises(FileExistsError):
            d.export_support_log(self.paths, path)
        self.assertEqual(path.read_text(), report)

    def test_ignore_links_and_bounded_tail(self):
        text = '{"event":"session_started"}\n'
        (self.root / "runtime.log").write_text(text * 30)
        try:
            os.symlink(self.root / "runtime.log", self.root / "runtime.log.2")
        except OSError:
            pass
        with patch.object(d, "_TAIL_BYTES", 130), patch.object(d, "_MAX_RECORDS", 2):
            h = d.export_support_log(self.paths, self.root / "r.txt")
        self.assertEqual(h["files_read"], 1)
        self.assertEqual(h["records"], 2)
        self.assertTrue(h["records_trimmed"])

    def test_empty_profile(self):
        h = d.export_support_log(self.paths, self.root / "empty.txt")
        self.assertEqual((h["records"], h["log_status"], h["build_id"]), (0, "no_logs", "unknown"))
