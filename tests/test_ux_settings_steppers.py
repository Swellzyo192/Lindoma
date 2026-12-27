"""Regression: the Windows theme used to paint two unmarked rectangles."""
import pytest

QtCore = pytest.importorskip("PyQt6.QtCore")
QtWidgets = pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtTest import QTest

from lindoma.ui import i18n
from lindoma.ui.chat_filter_settings import ChatFilterSettingsPanel, load_filter_settings
from lindoma.ui.number_stepper import NumberStepper
from lindoma.ui.theme import Appearance, theme_manager


@pytest.mark.parametrize("language", ["ru", "en"])
@pytest.mark.parametrize("mode", ["dark", "light"])
def test_chat_limit_actions_visibly_marked_and_reachable(tmp_path, monkeypatch, language, mode):
    monkeypatch.setattr(i18n, "_active", language)
    app = QtWidgets.QApplication.instance()
    manager = theme_manager()
    original_theme = manager.active
    manager.apply(Appearance(mode, "mint"))
    path = tmp_path / "settings.json"
    panel = ChatFilterSettingsPanel(settings_path=path)
    try:
        panel.resize(420, 350)
        panel.show()
        app.processEvents()
        assert len(panel.findChildren(NumberStepper)) == 4
        editor = panel.stream_limit
        step = editor.parentWidget()
        assert editor.buttonSymbols() == QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons
        assert step.focusProxy() is editor
        for button, mark in ((step.minus, "−"), (step.plus, "+")):
            assert button.text() == mark
            assert editor.accessibleName() in button.accessibleName()
            assert button.toolTip()
            assert button.focusPolicy() == QtCore.Qt.FocusPolicy.StrongFocus
            # Prove the marks are actually painted, not merely set as button text.
            before = button.grab().toImage()
            button.setFixedSize(button.size())
            button.setText("")
            after = button.grab().toImage()
            button.setText(mark)
            assert before != after
            assert button.width() >= 28 and button.height() >= 28
        for button, expected in ((step.plus, 501), (step.minus, 500)):
            QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
            assert editor.value() == expected
        editor.setFocus()
        QTest.keyClick(editor, QtCore.Qt.Key.Key_Up)
        assert editor.value() == 501
        editor.selectAll()
        QTest.keyClicks(editor, "750")
        QTest.keyClick(editor, QtCore.Qt.Key.Key_Return)
        assert editor.value() == 750
        assert not path.exists()
        assert panel.scroll.horizontalScrollBar().maximum() == 0
        # The save button sits outside the scrolling content, next to the readout.
        where = panel.save.mapTo(panel, QtCore.QPoint(0, 0))
        v = panel.scroll.verticalScrollBar()
        assert v.maximum() > 0
        v.setValue(v.maximum())
        assert where == panel.save.mapTo(panel, QtCore.QPoint(0, 0))
        QTest.mouseClick(panel.save, QtCore.Qt.MouseButton.LeftButton)
        assert load_filter_settings(path).stream_text_limit == 750
        editor.setValue(editor.maximum())
        assert not step.plus.isEnabled()
        editor.setValue(editor.minimum())
        assert not step.minus.isEnabled()
    finally:
        panel.close()
        manager.apply(original_theme)


def test_every_settings_stepper_mirrors_readonly_disabled_and_real_increment(monkeypatch):
    from lindoma.ui import plugin_settings as plugin
    from lindoma.ui import performance_settings as perf

    filters = ChatFilterSettingsPanel()
    performance = perf.PerformanceSettingsPanel()
    plugins = plugin.PluginSettingsPanel()
    for panel, count in ((filters, 4), (performance, 5), (plugins, 1)):
        numbers = panel.findChildren(QtWidgets.QAbstractSpinBox)
        assert len(numbers) == count
        for number in numbers:
            row = number.parentWidget()
            assert isinstance(row, NumberStepper)
            assert number.accessibleName()
            assert row.minus.text() == "−" and row.plus.text() == "+"
    perf_row = performance.threads.parentWidget()
    performance.engine.setCurrentIndex(performance.engine.findData("edge"))
    assert not perf_row.minus.isEnabled() and not perf_row.plus.isEnabled()
    performance.engine.setCurrentIndex(performance.engine.findData("piper"))
    assert perf_row.plus.isEnabled()
    gap = performance.gap
    gap.setValue(100)
    gap.parentWidget().plus.click()
    assert gap.value() == 150
    gap.setReadOnly(True)
    assert not gap.parentWidget().plus.isEnabled()
    gap.setReadOnly(False)
    assert gap.parentWidget().plus.isEnabled()
    group = performance.group_window
    group_row = group.parentWidget()
    performance.flags["group_duplicates"].setChecked(False)
    assert not group_row.minus.isEnabled() and not group_row.plus.isEnabled()
    performance.flags["group_duplicates"].setChecked(True)
    assert (group.minimum(), group.maximum()) == (2, 5)
    group.setValue(3)
    group_row.plus.click()
    assert group.value() == 4
    group_row.plus.click()
    assert group.value() == 5 and not group_row.plus.isEnabled()
    group_row.minus.click()
    assert group.value() == 4
    group.setReadOnly(True)
    assert not group_row.minus.isEnabled() and not group_row.plus.isEnabled()
    group.setReadOnly(False)
    assert group_row.minus.isEnabled() and group_row.plus.isEnabled()
    group.setValue(2)
    assert not group_row.minus.isEnabled()
    plugins.enabled.setChecked(False)
    assert not plugins.port.parentWidget().plus.isEnabled()
    plugins.enabled.setChecked(True)
    assert plugins.port.parentWidget().plus.isEnabled()


def test_settings_navigation_does_not_inflate_initial_small_window():
    from lindoma.ui.appearance import AppearanceDialog

    app = QtWidgets.QApplication.instance()
    dialog = AppearanceDialog()
    dialog.resize(520, 390)
    dialog.show()
    app.processEvents()
    assert dialog.size() == QtCore.QSize(520, 390)
    assert dialog.findChild(QtWidgets.QComboBox, "settings-section") is None
    assert dialog.navigation.isVisible()
    assert all(b.isVisible() and not b.text() and b.accessibleName() and not b.icon().isNull()
               for b in dialog.nav_buttons)
    dialog.resize(760, 680)
    app.processEvents()
    assert dialog.navigation.isVisible()
    assert all(b.isVisible() and b.text() == b.accessibleName() and not b.icon().isNull()
               for b in dialog.nav_buttons)
    dialog.close()


def test_dictionary_read_failure_cannot_overwrite_and_component_button_matches_action(monkeypatch):
    from lindoma.ui import accent_settings as accent

    def unreadable(*, strict):
        assert strict
        raise OSError()
    monkeypatch.setattr(accent.config, "get_dictionary", unreadable)
    monkeypatch.setattr(accent.config, "get_mode", lambda _profile: "auto")
    panel = accent.AccentSettings()
    assert panel.words.isReadOnly()
    assert not next(b for b in panel.findChildren(QtWidgets.QPushButton) if b.text() == i18n.tr("Сохранить словарь", "Save dictionary")).isEnabled()
    assert panel.status.text()
    assert panel.install.text() == i18n.tr("Открыть каталог CIS Base", "Open CIS Base catalog")
    calls = []
    panel.catalog_requested.connect(lambda: calls.append(True))
    panel.install.click()
    assert calls == [True]
