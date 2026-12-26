"""Public Qt entry points for the source manager; no site or audio hardware needed."""

import json
import time

import pytest

pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

from lindoma.core import community_voices as cv
from lindoma.ui.voice_catalog import VoiceCatalogWindow
from tests.test_community_voices import CFG, model, sha


def wait_for(app, predicate):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    assert predicate(), "catalogue worker did not update Qt"


def test_manager_import_and_metadata_then_install(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    from lindoma.core import voice_downloader

    monkeypatch.setattr(voice_downloader, "ensure_voice_index_copy", lambda: None)
    root = tmp_path / "cache"
    wnd = VoiceCatalogWindow(entries=[], cache_dir=root, player=lambda *_: None)
    wnd.show()
    try:
        wnd._community_btn.click()
        dlg = wnd._community_dialog
        local = tmp_path / "Алиса.onnx"
        local.write_bytes(model())
        local.with_suffix(".onnx.json").write_bytes(CFG)
        monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_: ([str(local)], ""))
        dlg.local.click()
        wait_for(app, lambda: not dlg._busy)
        assert "Готово: 1" in dlg.message.text()
        wnd._origin_combo.setCurrentIndex(wnd._origin_combo.findData("local"))
        assert [card.voice.name for card in wnd.cards()] == ["Алиса"]

        source = "https://voices.example.org/voices.json"
        audio_model = model(b"another")
        sample = {
            "name": "Борис",
            "language": "ru",
            "model": {
                "url": "bob.onnx",
                "bytes": len(audio_model),
                "sha256": sha(audio_model),
            },
            "config": {"url": "bob.onnx.json", "bytes": len(CFG), "sha256": sha(CFG)},
        }
        requests = []

        def stream(url, write, **kwargs):
            requests.append(url)
            write(
                json.dumps({"format": cv.TAG, "voices": [sample]}).encode()
                if url == source
                else CFG
                if url.endswith(".json")
                else audio_model
            )
            return url

        monkeypatch.setattr(cv, "transfer", stream)
        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
        dlg.url.setText(source)
        dlg.add.click()
        wait_for(app, lambda: not dlg._busy)
        assert requests == [source]
        dlg.reject()
        wnd._origin_combo.setCurrentIndex(wnd._origin_combo.findData("voices.example.org"))
        (card,) = wnd.cards()
        assert card.voice.name == "Борис" and not card.voice.is_local
        card._download_btn.click()
        wait_for(app, lambda: card.voice.is_local)
        assert len(requests) == 3
        assert cv.installed_pin(root, card.voice.id)
    finally:
        wnd.close()
        app.processEvents()
