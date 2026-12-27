"""Edit the local stress dictionary through the same controls as a desktop user."""
import json
from itertools import product

import pytest

QtWidgets = pytest.importorskip("PyQt6.QtWidgets")
from lindoma import user_paths
from lindoma.ui import i18n
from lindoma.ui.accent_settings import AccentSettings, parse_dictionary
from lindoma.tts import accent_config as config


@pytest.fixture
def profile(tmp_path, monkeypatch):
    paths = user_paths.UserDataPaths(tmp_path, portable=True)
    monkeypatch.setattr(user_paths, "_CURRENT", paths)
    paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
    return paths.settings_file


def save_button(panel):
    name = i18n.tr("Сохранить словарь", "Save dictionary")
    return next(button for button in panel.findChildren(QtWidgets.QPushButton) if button.text() == name)


@pytest.mark.parametrize(("language", "expected"), [("ru", "Строка 3"), ("en", "Line 3")])
def test_invalid_line_keeps_disk_and_draft_then_allows_correction(profile, monkeypatch, language, expected):
    monkeypatch.setattr(i18n, "_active", language)
    profile.write_text('{"theme": "dark", "accent_dictionary": {"кот":"к+от"}}', encoding="utf-8")
    before = profile.read_bytes()
    panel = AccentSettings()
    panel.resize(420, 390)
    panel.show()
    button = save_button(panel)
    draft = "кот = к+от\n\nКОТ = к+от"
    panel.words.setPlainText(draft)
    button.click()
    QtWidgets.QApplication.processEvents()
    assert expected in panel.status.text()
    assert i18n.tr("уже есть", "already listed") in panel.status.text()
    assert panel.horizontalScrollBar().maximum() == 0
    assert panel.words.toPlainText() == draft and profile.read_bytes() == before

    panel.words.setPlainText("Ёлка=ё\u0301лка")
    button.click()
    assert json.loads(profile.read_text(encoding="utf-8")) == {
        "theme": "dark", "accent_dictionary": {"ёлка": "+ёлка"},
    }
    panel.words.clear()
    button.click()
    assert json.loads(profile.read_text(encoding="utf-8"))["accent_dictionary"] == {}


@pytest.mark.parametrize("raw", [b"{", b'{"accent_dictionary": ["broken"]}', b'{"accent_dictionary": {"broken": 7}}'])
def test_unreadable_initial_dictionary_cannot_be_replaced(profile, raw):
    profile.write_bytes(raw)
    panel = AccentSettings()
    assert panel.words.isReadOnly() and not save_button(panel).isEnabled()
    save_button(panel).click()
    assert profile.read_bytes() == raw


@pytest.mark.parametrize("changed", [{"мир": "м+ир"}, ["invalid"]])
def test_external_change_is_not_overwritten(profile, changed):
    profile.write_text('{"accent_dictionary": {"кот":"к+от"}}', encoding="utf-8")
    panel = AccentSettings()
    panel.words.setPlainText("жук=ж+ук")
    profile.write_text(json.dumps({"accent_dictionary": changed}), encoding="utf-8")
    before = profile.read_bytes()
    save_button(panel).click()
    assert profile.read_bytes() == before
    assert panel.words.toPlainText() == "жук=ж+ук"
    assert i18n.tr("Словарь изменился", "dictionary changed") in panel.status.text()


def test_unrelated_profile_update_does_not_block_save(profile):
    panel = AccentSettings()
    panel.words.setPlainText("жук=ж+ук")
    profile.write_text('{"theme":"light"}', encoding="utf-8")
    save_button(panel).click()
    assert json.loads(profile.read_text(encoding="utf-8")) == {
        "theme": "light", "accent_dictionary": {"жук": "ж+ук"},
    }


@pytest.mark.parametrize(("entry", "reason"), [
    ("без знака", "format"), ("ab=+а", "word"), ("мак=ма+к", "mark"), ("мак=к+от", "mismatch"),
])
def test_validation_identifies_first_bad_line_without_echoing_input(entry, reason):
    with pytest.raises(ValueError) as error:
        parse_dictionary("кот=к+от\n\n" + entry)
    assert (error.value.line, error.value.reason) == (3, reason)
    assert entry not in str(error.value)


def test_bounded_dictionary_and_original_speech_fallback():
    words = ["к" + "".join(chars) + "а" for chars in product("абв", repeat=6)]
    pairs = ["{}={}+а".format(word, word[:-1]) for word in words[:257]]
    assert len(parse_dictionary("\n".join(pairs[:256]))) == 256
    with pytest.raises(ValueError) as error:
        parse_dictionary("\n".join(pairs))
    assert (error.value.line, error.value.reason) == (257, "limit")
    assert config.get_dictionary({"accent_dictionary": ["invalid"]}) == {}
