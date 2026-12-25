"""Offline regression fixtures: no native inference, speakers or remote assets."""

import io
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication, QMessageBox

from lindoma.tts import kokoro_engine as k
from lindoma.ui import voice_catalog as vc
from lindoma.ui.voice_packs import KOKORO_PACK


class InstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def spin(self, done):
        deadline = time.monotonic() + 3
        while not done() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(done())

    def test_explicit_download_progress_cancellation_and_no_hidden_fetch(self):
        with tempfile.TemporaryDirectory() as root:
            engine = k.KokoroEngine(root)
            with patch.object(k, "stream_artifact", side_effect=AssertionError):
                with self.assertRaises(k.KokoroModelNotReady):
                    engine.ensure_voice("af_heart")
                with self.assertRaises(k.KokoroModelNotReady):
                    engine.speak("test", "af_heart")
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as archive:
                for voice in k.KOKORO_VOICE_IDS:
                    archive.writestr(voice + ".npy", "fixture")
            assets = {k.MODEL_URL: b"model", k.VOICES_URL: buf.getvalue()}
            stop = threading.Event()
            events: list[float] = []

            def transfer(url, path, *, expected_size, origins, on_progress, check_cancelled):
                self.assertEqual(origins, k.KOKORO_ORIGINS)
                check_cancelled()
                path.write_bytes(assets[url])
                on_progress(100, expected_size / 2**20, expected_size / 2**20)
                return expected_size

            def cancel(*_: float) -> None:
                stop.set()

            def check():
                if stop.is_set():
                    raise InterruptedError

            with (
                patch.object(k, "MODEL_BYTES", len(assets[k.MODEL_URL])),
                patch.object(k, "VOICES_BYTES", len(assets[k.VOICES_URL])),
                patch.object(k, "stream_artifact", transfer),
            ):
                with self.assertRaises(InterruptedError):
                    engine.ensure_model(on_progress=cancel, check_cancelled=check)
                self.assertEqual(list(Path(root).iterdir()), [])
                stop.clear()
                engine.ensure_model(
                    on_progress=lambda p, d, t: events.append(p), check_cancelled=check
                )
                self.assertTrue(0 < events[0] < events[1] == 100)
                self.assertTrue(engine.is_ready())

    def test_gui_decline_single_job_cancel_then_install_all(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(vc, "_pack_key", return_value=(Path(root), KOKORO_PACK.key)),
            patch.object(vc.voice_downloader, "ensure_voice_index_copy"),
        ):
            ids = ["af_heart", "af_bella"]
            voices = [vc.CatalogVoice(v, v, "kokoro", "en", "female", "high") for v in ids]
            win = vc.VoiceCatalogWindow(entries=voices)
            a, b = win.cards()
            self.assertFalse(a._preview_btn.isEnabled())
            self.assertTrue(a._select_btn.isHidden())
            with patch.object(
                QMessageBox, "question", return_value=QMessageBox.StandardButton.No
            ) as confirm:
                a._download_btn.click()
                self.assertIn("353 746 785", confirm.call_args.args[2])
                self.assertIsNone(win._downloads.snapshot(a._download_key()))
            go = threading.Event()

            def install(_self, *, on_progress, check_cancelled):
                on_progress(10, 34, 337)
                while not go.wait(0.01):
                    check_cancelled()
                check_cancelled()

            with (
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
                patch.object(k.KokoroEngine, "ensure_model", install),
            ):
                try:
                    a._download_btn.click()
                    self.spin(lambda: b._progress.value() == 10)
                    self.assertEqual(len(win._downloads._jobs), 1)
                    b._cancel_btn.click()
                    self.spin(lambda: not win._downloads._jobs)
                    self.assertFalse(a.voice.is_local)
                    go.set()
                    a._download_btn.click()
                    self.spin(lambda: all(v.is_local for v in voices))
                    self.assertTrue(b._preview_btn.isEnabled())
                finally:
                    go.set()
                    win.close()

    def test_cold_piper_preview(self):
        card = vc.VoiceCatalogCard(vc.CatalogVoice("p", "P", "piper", "ru", "female", "high"))
        self.assertFalse(card._preview_btn.isEnabled())
        self.assertFalse(card._download_btn.isHidden())

    def test_hash_scan_off_gui_thread(self):
        started, release = threading.Event(), threading.Event()
        voice = vc.CatalogVoice("p", "P", "piper", "ru", "female", "high")
        caller = threading.current_thread()
        threads = []

        def verify(*_):
            threads.append(threading.current_thread())
            started.set()
            release.wait(2)
            return {"p"}

        with (
            patch.object(vc, "build_catalog_entries", return_value=[voice]),
            patch.object(vc, "_installed_entries", verify),
            patch.object(vc.voice_downloader, "ensure_voice_index_copy"),
        ):
            win = vc.VoiceCatalogWindow()
            try:
                self.assertTrue(started.wait(1))
                self.assertIsNot(threads[0], caller)
                self.assertFalse(win._scroll.isEnabled())
                release.set()
                self.spin(lambda: win._scroll.isEnabled())
                self.assertTrue(win.cards()[0].voice.is_local)
            finally:
                release.set()
                win.close()

    def test_shutdown_drains_without_blocking_qt(self):
        manager = vc._CatalogDownloads(self.app)
        started, release = threading.Event(), threading.Event()

        def install(_, *, check_cancelled, **kwargs):
            started.set()
            release.wait(2)
            check_cancelled()

        with (
            patch.object(self.app, "_lindoma_catalog_downloads", manager, create=True),
            patch.object(k.KokoroEngine, "ensure_model", install),
            tempfile.TemporaryDirectory() as root,
        ):
            try:
                manager.start((Path(root), KOKORO_PACK.key), None)
                self.assertTrue(started.wait(1))
                self.assertFalse(vc.request_catalog_shutdown())
                self.assertTrue(next(iter(manager._jobs.values())).isInterruptionRequested())
                release.set()
                self.spin(vc.request_catalog_shutdown)
            finally:
                release.set()
                manager._shutdown()
