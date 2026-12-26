"""Per-engine controls distinguish an actual execution probe from an adapter name."""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch


class PerformancePanelTest(unittest.TestCase):
    def test_device_evidence_readonly_and_save(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        from lindoma.ui import performance_settings as ui

        app = QApplication.instance() or QApplication([])
        hw = SimpleNamespace(
            cpu_label="Test", physical=2, logical=4, gpu_label="Detected GPU", ram_gib=8, vram_gib=2
        )
        with (
            patch.object(
                ui.performance,
                "get_preference",
                return_value=SimpleNamespace(mode="auto", threads=0),
            ),
            patch.object(ui.performance, "save_preference") as save,
        ):
            panel = ui.PerformanceSettingsPanel()
            panel._receive(hw, {"onnx": ("cpu",), "silero": ("cpu",), "silero_cis": ("cpu",)})
            panel.engine.setCurrentIndex(panel.engine.findData("piper"))
            self.assertFalse(panel.mode.model().item(panel.mode.findData("cuda")).isEnabled())
            self.assertIn("Detected GPU", panel.hardware.text())
            panel.threads.setValue(2)
            panel.save.click()
            save.assert_called_once_with("piper", "auto", threads=2)
            panel._receive(
                hw, {"onnx": ("cpu", "cuda"), "silero": ("cpu",), "silero_cis": ("cpu",)}
            )
            self.assertTrue(panel.mode.model().item(panel.mode.findData("cuda")).isEnabled())
            panel.engine.setCurrentIndex(panel.engine.findData("silero"))
            self.assertFalse(panel.mode.model().item(panel.mode.findData("cuda")).isEnabled())
            panel._receive(
                hw, {"onnx": ("cpu",), "silero": ("cpu", "cuda"), "silero_cis": ("cpu",)}
            )
            self.assertTrue(panel.mode.model().item(panel.mode.findData("cuda")).isEnabled())
            panel.engine.setCurrentIndex(panel.engine.findData("silero_cis"))
            self.assertFalse(panel.mode.model().item(panel.mode.findData("cuda")).isEnabled())
            with (
                patch.object(ui.sys, "platform", "win32"),
                patch.object(ui.platform, "machine", return_value="AMD64"),
                patch("lindoma.core.privacy.offline_enabled", return_value=False),
                patch.object(
                    ui.QMessageBox, "question", return_value=ui.QMessageBox.StandardButton.No
                ) as confirm,
                patch.object(ui, "Thread") as worker,
            ):
                panel._update()
                panel.accelerator_install.click()
                confirm.assert_called_once()
                worker.assert_not_called()
            for key in ("edge", "rvc"):
                panel.engine.setCurrentIndex(panel.engine.findData(key))
                self.assertFalse(panel.threads.isEnabled())
                self.assertFalse(panel.save.isEnabled())
            panel.close()
            app.processEvents()
