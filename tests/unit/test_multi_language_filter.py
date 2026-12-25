"""Filtering voices by several languages."""

from __future__ import annotations

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from PyQt6.QtWidgets import QApplication

from lindoma.ui.language_filter import BILINGUAL, LanguageFilter, accepts

AVA = "en-US-AvaMultilingualNeural"
VOICES = [("irina", "ru_RU"), ("svetlana", "ru-RU"), (AVA, "en-US"), ("katja", "de-DE")]


@pytest.fixture
def language_filter() -> LanguageFilter:
    result = LanguageFilter()
    result.set_options(VOICES)
    return result


def _accepted(language_filter: LanguageFilter) -> list[str]:
    return [voice for voice, tag in VOICES if accepts(language_filter.selected, tag, voice)]


@pytest.mark.parametrize(
    ("selected", "accepted"),
    [
        ([], ["irina", "svetlana", AVA, "katja"]),
        (["ru"], ["irina", "svetlana"]),
        (["ru", "de"], ["irina", "svetlana", "katja"]),
        ([BILINGUAL], [AVA]),
    ],
)
def test_voice_passes_when_any_selected_language_matches(
    language_filter: LanguageFilter, selected: list[str], accepted: list[str]
) -> None:
    language_filter.select(selected)
    assert _accepted(language_filter) == accepted


def test_text_names_the_selection(language_filter: LanguageFilter) -> None:
    assert language_filter.currentText() == "Все языки"
    language_filter.select(["de"])
    assert language_filter.currentText() == "Немецкий"
    language_filter.select(["de", "ru"])
    assert language_filter.currentText() == "Языков: 2"
    assert "Русский" in language_filter.toolTip()


def test_popup_selects_several_languages(language_filter: LanguageFilter) -> None:
    changes: list[frozenset[str]] = []
    language_filter.changed.connect(lambda: changes.append(language_filter.selected))
    language_filter.show()
    language_filter.showPopup()
    popup = language_filter._popup
    assert popup is not None
    popup.boxes["ru"].click()
    popup.boxes["de"].click()
    assert changes == [frozenset({"ru"}), frozenset({"ru", "de"})]
    language_filter.hidePopup()
    QApplication.processEvents()
    assert language_filter._popup is None
    language_filter.close()


def test_new_voices_keep_the_selection_that_still_exists(language_filter: LanguageFilter) -> None:
    language_filter.select(["ru", "de"])
    language_filter.set_options([("irina", "ru_RU"), ("jenny", "en-US")])
    assert language_filter.selected == frozenset({"ru"})
