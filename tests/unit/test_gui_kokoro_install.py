"""Offline regression fixtures: no native inference, speakers or remote assets."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication, QMessageBox
from lindoma.tts import kokoro_engine as k
from lindoma.ui import voice_catalog as vc


class InstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def spin(self, done):
        deadline = time.monotonic() + 3
        while not done() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(done())

    def test_explicit_download_progress_cancellation_and_no_hidden_fetch(self):
        with tempfile.TemporaryDirectory() as root:
            engine = k.KokoroEngine(root)
            with patch.object(k, 'stream_artifact', side_effect=AssertionError):
                with self.assertRaises(k.KokoroModelNotReady):
                    engine.ensure_voice("af_heart")
                with self.assertRaises(k.KokoroModelNotReady):
                    engine.speak("test", "af_heart")
            from tests.kokoro_fixture import pair, pins
            model, styles = pair()
            assets = {k.MODEL_URL: model, k.VOICES_URL: styles}
            stop = threading.Event()
            events = []

            def transfer(url, path, *, expected_size, expected_sha256, origins, on_progress, check_cancelled):
                self.assertEqual(origins, k.KOKORO_ORIGINS)
                check_cancelled()
                path.write_bytes(assets[url])
                on_progress(100, expected_size / 2**20, expected_size / 2**20)
                return expected_size

            def check():
                if stop.is_set():
                    raise InterruptedError

            with patch.multiple(k, **pins(model, styles)), patch.object(k, 'stream_artifact', transfer):
                with self.assertRaises(InterruptedError):
                    engine.ensure_model(on_progress=lambda *_: stop.set(), check_cancelled=check)
                self.assertEqual(list(Path(root).iterdir()), [])
                stop.clear()
                engine.ensure_model(on_progress=lambda p, d, t: events.append(p), check_cancelled=check)
                self.assertTrue(0 < events[0] < events[1] == 100)
                self.assertTrue(engine.is_ready())

    def test_gui_decline_single_job_cancel_then_install_all(self):
        with tempfile.TemporaryDirectory() as root, patch.object(vc, '_kokoro_pack_key',
                return_value=(Path(root), vc._KOKORO_PACK)), patch.object(
                    vc.voice_downloader, 'ensure_voice_index_copy'):
            ids = ['af_heart', 'af_bella']
            voices = [vc.CatalogVoice(v, v, 'kokoro', 'en', 'female', 'high') for v in ids]
            win = vc.VoiceCatalogWindow(entries=voices)
            (a,) = win.cards()
            self.assertIsInstance(a, vc.VoicePackageCard)
            self.assertEqual([v.id for v in a.members], ids)
            self.assertEqual(a.selector.count(), 2)
            a.toggle.setChecked(True)
            self.assertTrue(a._preview_btn.isEnabled())  # bundled demo, not a local model
            self.assertIn(a._preview_btn.text(), ("Демо · офлайн", "Demo · offline"))
            self.assertTrue(a._select_btn.isHidden())
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No) as confirm:
                a._download_btn.click()
                self.assertIn(confirm.call_args.args[2].replace(",", "."), (
                    "Скачать или проверить пакет стандартных голосов Kokoro (337.4 МиБ)? Русская адаптация устанавливается отдельно.",
                    "Install or verify the stock Kokoro package (337.4 MiB)? The Russian adaptation is separate.",
                ))
                self.assertIsNone(win._downloads.snapshot(a._download_key()))
            go = threading.Event()
            def install(_self, *, on_progress, check_cancelled):
                on_progress(10, 34, 337)
                while not go.wait(.01):
                    check_cancelled()
                check_cancelled()
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes), patch.object(
                    k.KokoroEngine, 'ensure_model', install):
                try:
                    a._download_btn.click()
                    self.spin(lambda: a._progress.value() == 10)
                    key = a._download_key()
                    a.selector.setCurrentIndex(1)
                    self.assertEqual(a.voice.id, 'af_bella')
                    self.assertEqual(a._download_key(), key)
                    self.assertEqual(len(win._downloads._jobs), 1)
                    a._cancel_btn.click()
                    self.spin(lambda: not win._downloads._jobs)
                    self.assertFalse(any(v.is_local for v in voices))
                    go.set()
                    a._download_btn.click()
                    self.spin(lambda: all(v.is_local for v in voices))
                    self.assertTrue(a._preview_btn.isEnabled())
                    a.selector.setCurrentIndex(0)
                    self.assertTrue(a.voice.is_local)
                    self.assertTrue(a._preview_btn.isEnabled())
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

        with patch.object(vc, "build_catalog_entries", return_value=[voice]), patch.object(
                vc, "_installed_entries", verify), patch.object(vc.voice_downloader, "ensure_voice_index_copy"):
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
        with patch.object(self.app, "_lindoma_catalog_downloads", manager, create=True), patch.object(
                k.KokoroEngine, 'ensure_model', install), tempfile.TemporaryDirectory() as root:
            try:
                manager.start((Path(root), vc._KOKORO_PACK), None)
                self.assertTrue(started.wait(1))
                self.assertFalse(vc.request_catalog_shutdown())
                self.assertTrue(next(iter(manager._jobs.values())).isInterruptionRequested())
                release.set()
                self.spin(vc.request_catalog_shutdown)
            finally:
                release.set()
                manager._shutdown()
