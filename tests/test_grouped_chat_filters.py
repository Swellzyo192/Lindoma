"""Chat category embeds the canonical controls in one outer scroll."""

from unittest.mock import Mock

import pytest

QtCore = pytest.importorskip("PyQt6.QtCore")
QtWidgets = pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtTest import QTest

from lindoma.core.message_filters import load_filter_settings
from lindoma.ui import i18n
from lindoma.ui.chat_filter_settings import ChatFilterSettingsPanel
from lindoma.ui.number_stepper import NumberStepper
from lindoma.ui.theme import Appearance, theme_manager


@pytest.mark.parametrize("language", ["ru", "en"])
@pytest.mark.parametrize("mode", ["dark", "light"])
def test_embedded_chat_card_control_ownership_and_compact_save(tmp_path, monkeypatch, language, mode):
    monkeypatch.setattr(i18n, "_active", language)
    app = QtWidgets.QApplication.instance()
    manager = theme_manager()
    original_theme = manager.active
    path = tmp_path / "settings.json"
    manager.apply(Appearance(mode, "mint"))
    host = QtWidgets.QScrollArea()
    host.setWidgetResizable(True)
    panel = ChatFilterSettingsPanel(settings_path=path, embedded=True)
    host.setWidget(panel)
    try:
        host.resize(450, 390)
        host.show()
        app.processEvents()
        assert not panel.findChildren(QtWidgets.QScrollArea)
        assert host.horizontalScrollBar().maximum() == 0
        limits = panel.findChild(QtWidgets.QFrame, "chatLimitsCard")
        words = panel.findChild(QtWidgets.QFrame, "chatWordsAndLinksCard")
        assert len(limits.findChildren(NumberStepper)) == 4
        for control in (panel.stream_limit, panel.test_limit, panel.cooldown, panel.age):
            assert limits.isAncestorOf(control) and not words.isAncestorOf(control)
        for control in (panel.links, panel.swears, panel.replacement, panel.words,
                        panel.disguised_words, panel.extended_disguises, panel.whole_script_disguises,
                        *panel.preset_checks.values(), *panel.platform_buttons.values()):
            assert words.isAncestorOf(control) and not limits.isAncestorOf(control)
            assert control.objectName()
            assert panel.findChildren(QtWidgets.QWidget, control.objectName()) == [control]
        assert limits.mapTo(panel, QtCore.QPoint()).y() < words.mapTo(panel, QtCore.QPoint()).y()

        notified = Mock()
        panel.test_limit_saved.connect(notified)
        panel.stream_limit.setValue(700)
        panel.test_limit.setValue(650)
        panel.cooldown.setValue(3)
        panel.age.setValue(25)
        panel.links.setCurrentIndex(panel.links.findData("replace"))
        panel.swears.setCurrentIndex(panel.swears.findData("replace"))
        panel.replacement.setText("filtered phrase")
        panel.words.setPlainText("fixturemarker")
        panel.disguised_words.setChecked(True)
        panel.extended_disguises.setChecked(True)
        panel.whole_script_disguises.setChecked(True)
        panel.preset_checks["youtube_insults"].setChecked(True)
        assert not path.exists()
        host.ensureWidgetVisible(panel.save, 0, 0)
        app.processEvents()
        assert host.viewport().rect().contains(panel.save.mapTo(host.viewport(), panel.save.rect().center()))
        QTest.mouseClick(panel.save, QtCore.Qt.MouseButton.LeftButton)
        saved = load_filter_settings(path, strict=True)
        assert (saved.stream_text_limit, saved.test_text_limit) == (700, 650)
        assert (saved.cooldown_seconds, saved.max_message_age_s) == (3, 25)
        assert (saved.link_mode, saved.swear_mode, saved.swear_replacement) == ("replace", "replace", "filtered phrase")
        assert saved.swear_words == ["fixturemarker"]
        assert saved.preset_ids == ["youtube_insults"]
        assert saved.match_disguised_words and saved.match_extended_disguises and saved.match_whole_script_disguises
        notified.assert_called_once_with(650)
    finally:
        host.close()
        manager.apply(original_theme)


def test_embedded_cannot_overwrite_invalid_profile_and_reload_builds_single_editor(tmp_path):
    path = tmp_path / "settings.json"
    raw = b'{"filters":{"swear_words":"invalid"}}'
    path.write_bytes(raw)
    panel = ChatFilterSettingsPanel(settings_path=path, embedded=True)
    host = QtWidgets.QScrollArea()
    host.setWidgetResizable(True)
    host.setWidget(panel)
    host.show()
    assert not hasattr(panel, "save")
    assert path.read_bytes() == raw
    path.write_text('{"filters":{"swear_words":["fixturemarker"]}}', encoding="utf-8")
    retry = panel.findChild(QtWidgets.QPushButton, "filterPolicyReload")
    QTest.mouseClick(retry, QtCore.Qt.MouseButton.LeftButton)
    app = QtWidgets.QApplication.instance()
    app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    app.processEvents()
    assert panel.words.toPlainText() == "fixturemarker"
    assert len(panel.findChildren(NumberStepper)) == 4
    assert len(panel.findChildren(QtWidgets.QFrame, "chatLimitsCard")) == 1
    assert len(panel.findChildren(QtWidgets.QFrame, "chatWordsAndLinksCard")) == 1
    assert not panel.findChildren(QtWidgets.QScrollArea)
    host.close()
