"""User actions in the settings UI, without network, real installers or live devices."""

import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class SettingsFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            raise unittest.SkipTest("Qt6 unavailable")
        cls.app = QApplication.instance() or QApplication([])

    def test_skip_not_blocked_by_unused_invalid_replacement(self):
        from lindoma.ui.chat_filter_settings import ChatFilterSettingsPanel, load_filter_settings

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "settings.json"
            w = ChatFilterSettingsPanel(settings_path=path)
            w.swears.setCurrentIndex(w.swears.findData("replace"))
            w.replacement.setText("")
            w.swears.setCurrentIndex(w.swears.findData("skip"))
            w.cooldown.setValue(2)
            w.save.click()
            cfg = load_filter_settings(path)
            self.assertTrue(path.exists())
            self.assertEqual(
                (cfg.cooldown_seconds, cfg.swear_mode, cfg.swear_replacement), (2, "skip", "***")
            )

    def test_library_selection_populates_actual_target_and_decline_keeps_it(self):
        from PyQt6.QtWidgets import QMessageBox

        from lindoma.ui import rvc_voice_library as m

        w = m.RvcVoiceLibrary()
        p = m.RvcVoiceProfile("Two", "model_2")
        w.rows = [p]
        w.listing.addItem(p.name)
        w.listing.setCurrentRow(0)
        self.assertEqual((w.name.text(), w.model.text()), ("Two", "model_2"))
        with (
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No),
            patch.object(m, "delete_profile") as delete,
        ):
            w.run("delete")
            delete.assert_not_called()

    def test_cuda_install_disables_apply_until_completion(self):
        from lindoma.ui import performance_settings as m

        w = m.PerformanceSettingsPanel()
        w._install_event = Event()
        w._update()
        with patch.object(m.performance, "save_preference") as save:
            self.assertFalse(w.save.isEnabled())
            self.assertFalse(w.mode.isEnabled())
            self.assertFalse(w.threads.isEnabled())
            w._save()
            save.assert_not_called()
        w._cancel_cuda()
        self.assertTrue(w._install_event.is_set())
        self.assertFalse(w.accelerator_cancel.isEnabled())

    def test_accent_cancel_has_distinct_status_and_recoverable_button(self):
        from lindoma.ui import accent_settings as m

        with (
            patch.object(m.config, "get_mode", return_value="manual"),
            patch.object(m.config, "get_dictionary", return_value={}),
        ):
            w = m.AccentSettings()
        w._busy = True
        w.cancel_install.show()
        w.cancel_install.click()
        self.assertTrue(w._cancel.is_set())
        self.assertFalse(w.cancel_install.isEnabled())
        w._installed(False)
        self.assertFalse(w._busy)
        self.assertTrue(w.cancel_install.isHidden())
        self.assertEqual(
            w.status.text(),
            m.tr("Установка RUAccent отменена.", "RUAccent installation cancelled."),
        )

    def test_export_txt_selection_preserves_extension(self):
        from lindoma.core import diagnostics
        from lindoma.ui import diagnostics_panel as m

        w = m.DiagnosticsPanel(paths=object())

        class Sync:
            def __init__(self, *, target, **kw):
                self.target = target

            def start(self):
                self.target()

        with (
            patch.object(
                m.QFileDialog,
                "getSaveFileName",
                return_value=("report", m.tr("Текст (*.txt)", "Text (*.txt)")),
            ),
            patch.object(m, "Thread", Sync),
            patch.object(
                diagnostics,
                "export_support_log",
                return_value={"log_status": "no_logs", "records": 0},
            ) as export,
        ):
            w.export.click()
            self.app.processEvents()
            self.assertEqual(export.call_args.args[1], Path("report.txt"))
            self.assertTrue(w.export.isEnabled())
