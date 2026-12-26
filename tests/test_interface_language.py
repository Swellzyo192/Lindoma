"""Language preference is scoped to the current profile, not to the OS or engine."""

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6.QtWidgets")
from lindoma.core.settings_store import SettingsFormatError
from lindoma.ui import i18n


@pytest.fixture(autouse=True)
def isolated_language(monkeypatch):
    for name in ("_active", "_path", "_choice"):
        monkeypatch.setattr(i18n, name, getattr(i18n, name))


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        (["ru-Cyrl-RU", "en-US"], "ru"),
        (["en-GB", "ru"], "en"),
        (["de-DE", "ru"], "en"),
        (["RU_ru"], "ru"),
        ([], "en"),
    ],
)
def test_system_uses_preferred_ui_language(monkeypatch, tags, expected):
    locale = SimpleNamespace(uiLanguages=lambda: tags, name=lambda: "C")
    monkeypatch.setattr(i18n, "QLocale", SimpleNamespace(system=lambda: locale))
    assert i18n.system_language() == expected


def test_preference_deferred_and_profile_specific(tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "system_language", lambda: "ru")
    p, other = tmp_path / "portable/settings.json", tmp_path / "other/settings.json"
    p.parent.mkdir()
    p.write_text('{"engine": "piper", "appearance": {"mode": "dark"}}')
    assert i18n.configure(p) == "ru"
    i18n.save_preference("en")
    assert i18n.tr("Голос", "Voice") == "Голос"
    assert i18n.preference() == "en"
    assert i18n.configure(other) == "ru" and not other.exists()
    assert i18n.configure(p) == "en" and i18n.tr("Голос", "Voice") == "Voice"
    i18n.save_preference("system")
    assert i18n.configure(p) == "ru"
    assert json.loads(p.read_bytes()) == {
        "engine": "piper",
        "appearance": {"mode": "dark"},
        "interface_language": "system",
    }


def test_damaged_profile_not_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "system_language", lambda: "en")
    p = tmp_path / "settings.json"
    p.write_bytes(b"bad")
    assert i18n.configure(p) == "en"
    with pytest.raises(SettingsFormatError):
        i18n.save_preference("ru")
    assert p.read_bytes() == b"bad" and i18n.preference() == "system"


def test_language_control_persists_without_restarting_window(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QApplication

    from lindoma.ui.appearance import AppearanceDialog
    from lindoma.ui.theme import theme_manager

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(i18n, "system_language", lambda: "en")
    settings = tmp_path / "settings.json"
    i18n.configure(settings)
    theme_manager().load(settings)
    dialog = AppearanceDialog()
    try:
        box = dialog.language_combo
        assert [box.itemData(i) for i in range(box.count())] == ["system", "ru", "en"]
        assert dialog.windowTitle() == "Settings · Lindoma"
        box.setCurrentIndex(box.findData("ru"))
        app.processEvents()
        assert i18n.language() == "en"
        assert json.loads(settings.read_bytes())["interface_language"] == "ru"
    finally:
        dialog.close()
    assert i18n.configure(settings) == "ru"
    second = AppearanceDialog()
    assert second.windowTitle() == "Настройки · Lindoma"
    assert second.language_combo.currentData() == "ru"
    second.close()
