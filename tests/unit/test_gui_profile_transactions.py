"""Profile transaction and favorite regressions. Requires no Qt or live profile."""

import json
import multiprocessing
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from lindoma.core.settings_store import SettingsFormatError, update_settings
from lindoma.voices.registry import VoiceRegistry


def process_write(path, key, ready, start):
    ready.put(True)
    start.wait(10)

    def write(state):
        time.sleep(0.06)
        state[key] = True

    update_settings(path, write)


class ProfileTransactions(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "settings.json"

    def test_multiple_processes_merge(self):
        self.path.write_text('{"existing": 1}')
        ctx = multiprocessing.get_context("spawn")
        ready, start = ctx.Queue(), ctx.Event()
        ps = [
            ctx.Process(target=process_write, args=(self.path, key, ready, start))
            for key in ("appearance", "filters")
        ]
        for proc in ps:
            proc.start()
        try:
            for proc in ps:
                ready.get(timeout=15)
            start.set()
            for proc in ps:
                proc.join(10)
                self.assertEqual(proc.exitcode, 0)
        finally:
            for proc in ps:
                if proc.is_alive():
                    proc.terminate()
                    proc.join(5)
            ready.close()
        self.assertEqual(
            json.loads(self.path.read_text()), {"existing": 1, "appearance": True, "filters": True}
        )

    def test_invalid_refused_before_mutation(self):
        for raw in (b"{", b"[]", b"\xff"):
            self.path.write_bytes(raw)
            with self.assertRaises(SettingsFormatError):
                update_settings(self.path, lambda _: self.fail("unexpected edit"))
            self.assertEqual(self.path.read_bytes(), raw)

    def test_readonly_and_unreadable_preserve_profile(self):
        self.path.write_bytes(b"{}")
        self.path.chmod(0o400)
        try:
            with self.assertRaises(PermissionError):
                update_settings(self.path, lambda state: state.clear())
        finally:
            self.path.chmod(0o600)
        with patch.object(Path, "open", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                update_settings(self.path, lambda state: state.clear())
        self.assertEqual(self.path.read_bytes(), b"{}")

    def test_two_registries_merge_and_failed_commit_does_not_change_memory(self):
        a, b = VoiceRegistry(self.root), VoiceRegistry(self.root)
        a.favorite_voice("one")
        b.favorite_voice("two")
        a.set_rating("one", 4)
        self.assertTrue(a.is_favorite("two"))
        with patch("lindoma.core.settings_store.os.replace", side_effect=PermissionError):
            for call in (
                lambda: a.unfavorite_voice("one"),
                lambda: a.set_rating("one", 2),
                lambda: a.favorite_voice("three"),
            ):
                with self.assertRaises(PermissionError):
                    call()
        for reg in (a, VoiceRegistry(self.root)):
            self.assertTrue(reg.is_favorite("one") and reg.is_favorite("two"))
            self.assertFalse(reg.is_favorite("three"))
            self.assertEqual(reg.get_rating("one"), 4)


if __name__ == "__main__":
    unittest.main()
