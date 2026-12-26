"""Public import controls: explicit local files, consent, no automatic switch."""

from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

from lindoma.tts import custom_kokoro, silero_assets
from lindoma.ui.community_catalog import CommunityDialog


def test_multi_kokoro_files_and_exact_results(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    dlg = CommunityDialog(tmp_path / "piper")
    model = str(tmp_path / "model.onnx")
    a, b = str(tmp_path / "af_a.npy"), str(tmp_path / "bf_b.bin")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (model, ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_: ([a, b], ""))
    calls = []

    def import_pack(m, style, **kwargs):
        calls.append((m, style))
        return ["userkokoro-test-" + style[-5]]

    monkeypatch.setattr(custom_kokoro, "import_kokoro_pack", import_pack)
    results = []
    monkeypatch.setattr(dlg, "_run", lambda fn: results.append(fn(lambda: None)))
    dlg._kokoro(True)
    assert calls == [(model, a), (model, b)] and results[0][0]
    dlg.close()


def test_untrusted_silero_control_absent(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    dlg = CommunityDialog(tmp_path / "piper")
    assert not hasattr(dlg, "silero")
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *_: pytest.fail("Unexpected file prompt")
    )
    dlg._silero(True)
    dlg.close()
