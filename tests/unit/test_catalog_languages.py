"""Both UI languages must preserve voice identity and the synthesis language."""

import pytest

pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtWidgets import QApplication

from lindoma.ui import catalog_errors, community_catalog, i18n, voice_catalog


@pytest.mark.parametrize("language", ["en", "ru"])
def test_catalog_and_import_language(monkeypatch, tmp_path, language):
    ru = language == "ru"
    translate = lambda russian, english: russian if ru else english
    monkeypatch.setattr(i18n, "_active", language)
    app = QApplication.instance() or QApplication([])
    voice = voice_catalog.CatalogVoice(
        "fixture-ru", "Тестовый голос", "edge", "ru", "female", "medium"
    )
    window = voice_catalog.VoiceCatalogWindow(entries=[voice], cache_dir=tmp_path)
    dialog = community_catalog.CommunityDialog(tmp_path, window)
    try:
        assert window._count_label.text() == translate("Найдено: 1", "Found: 1")
        assert window._engine_combo.itemText(0) == translate("Движок: все", "Engine: all")
        assert window._gender_combo.itemText(1) == translate("Женский", "Female")
        assert window._gender_combo.itemData(1) == "female"
        assert window._cards[0]._preview_btn.text() == translate("Послушать", "Listen")
        assert window._cards[0].voice.name == "Тестовый голос"
        assert voice_catalog.preview_text("ru") == "Привет, это тест голоса"
        assert dialog.add.text() == translate("Подключить каталог", "Connect catalog")
        dialog._fetch("")
        assert dialog.message.text() == catalog_errors.catalog_error(
            "Нужна публичная HTTPS-ссылка без учётных данных."
        )
        assert catalog_errors.catalog_error("Голос.onnx: Рядом нет Голос.onnx.json") == translate(
            "Голос.onnx: Рядом нет Голос.onnx.json",
            "Голос.onnx: Missing companion file: Голос.onnx.json",
        )
    finally:
        dialog.close()
        window.close()
        app.processEvents()
