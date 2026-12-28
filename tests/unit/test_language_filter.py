"""Language filters show names, filter by code and open a short list."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from PyQt6.QtWidgets import QApplication, QComboBox, QLabel

from lindoma.ui.languages import NAMES, language_options
from lindoma.ui.theme import WINUI_STYLESHEET
from lindoma.ui.voice_catalog import CatalogVoice, VoiceCatalogCard
from lindoma.ui.voice_picker import VoiceCard, VoicePicker
from lindoma.voices.registry import VoiceRegistry

if TYPE_CHECKING:
    from pathlib import Path


def test_russian_and_english_come_first_then_names_in_order() -> None:
    options = language_options(["af", "en", "ja", "ru", "xx"])
    assert [code for _name, code in options] == ["ru", "en", "xx", "af", "ja"]
    assert options[0] == ("Русский", "ru")
    assert options[2] == ("xx", "xx")


def test_registry_returns_only_the_asked_language(tmp_path: Path) -> None:
    voices = VoiceRegistry(tmp_path).get_voices_by_language("ru")
    assert voices
    assert all(voice.language == "ru" for voice in voices)


def test_picker_filters_by_the_code_behind_the_name(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    registry = VoiceRegistry(tmp_path)
    assert set(registry.languages) <= set(NAMES)
    picker = VoicePicker(registry)
    picker.lang_combo.setCurrentText("Русский")
    app.processEvents()
    count = len(registry.get_voices_by_language("ru"))
    assert count > 0
    assert picker._page_caption.text().startswith(f"Найдено: {count} ")
    picker.lang_combo.setCurrentIndex(0)
    total = len(registry.get_all_voices())
    assert picker._page_caption.text().startswith(f"Найдено: {total} ")
    picker.deleteLater()


def test_long_list_opens_with_a_limited_height() -> None:
    app = QApplication.instance() or QApplication([])
    combo = QComboBox()
    combo.setStyleSheet(WINUI_STYLESHEET)
    combo.addItems([str(number) for number in range(80)])
    combo.show()
    combo.showPopup()
    app.processEvents()
    view = combo.view()
    assert view is not None
    popup = view.window()
    assert popup is not None
    row = view.sizeHintForRow(0)
    assert popup.height() <= row * (combo.maxVisibleItems() + 2)
    combo.hidePopup()
    combo.deleteLater()


def test_cards_show_the_language_name(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    voice = VoiceRegistry(tmp_path).get_voices_by_language("en")[0]
    entry = CatalogVoice("v", "V", "piper", language="en", gender="", quality="")
    for card in (VoiceCard(voice), VoiceCatalogCard(entry)):
        texts = [label.text() for label in card.findChildren(QLabel)]
        assert "Английский" in texts
        assert "en" not in texts
        card.deleteLater()
    app.processEvents()


def test_picker_search_accepts_the_russian_language_name(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    registry = VoiceRegistry(tmp_path)
    picker = VoicePicker(registry)
    picker._search_edit.setText("английский")
    app.processEvents()
    count = len(registry.get_voices_by_language("en"))
    assert picker._page_caption.text().startswith(f"Найдено: {count} ")
    picker.deleteLater()
