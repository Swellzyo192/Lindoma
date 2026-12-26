"""Small desktop controls, tested with real Qt widgets and the app stylesheet."""
import pytest

W = pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtTest import QTest


@pytest.mark.parametrize("locale,empty,bilingual", [
    ("ru", "Язык не найден", "Русский и английский"),
    ("en", "No matching languages", "Russian and English"),
])
def test_language_popup_no_matches_keeps_selection(monkeypatch, locale, empty, bilingual):
    from lindoma.ui import i18n
    from lindoma.ui.language_filter import LanguageFilter

    monkeypatch.setattr(i18n, "_active", locale)
    combo = LanguageFilter()
    combo.set_options(["ru", "en", "ar", "ja", "de", "fr", "it", "zh", "pl", "af", "cs"], True)
    combo.show()
    combo.showPopup()
    W.QApplication.processEvents()
    menu = combo._menu
    search = menu.findChild(W.QLineEdit)
    boxes = menu.findChildren(W.QCheckBox)
    notice = menu.findChild(W.QLabel, "languageNoMatches")
    assert search.accessibleName() and not notice.isVisible()
    next(box for box in boxes if bilingual in box.text()).click()
    assert combo.selected == {"universal"}
    search.setText("zzzzzz")
    assert all(not box.isVisible() for box in boxes)
    assert notice.isVisible() and notice.text() == empty
    search.clear()
    assert not notice.isVisible() and combo.selected == {"universal"}
    menu.close()
    combo.close()


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_rate_steps_follow_editor_lock_and_have_visible_symbols(mode):
    from lindoma.ui.speed_control import SpeedControl
    from lindoma.ui.theme import Appearance, theme_manager

    manager = theme_manager()
    original = manager.active
    control = SpeedControl()
    try:
        manager.apply(Appearance(mode=mode))
        control.show()
        W.QApplication.processEvents()
        inc = control.findChild(W.QToolButton, "speed_faster")
        dec = control.findChild(W.QToolButton, "speed_slower")
        assert (dec.text(), inc.text()) == ("−", "+")
        for btn in (dec, inc):
            assert btn.property("role") == "numberStep"
            assert btn.isVisible() and btn.accessibleName() and btn.toolTip()
            assert btn.width() > btn.fontMetrics().horizontalAdvance(btn.text())
        control.editor.setEnabled(False)
        assert not inc.isEnabled() and not dec.isEnabled()
        QTest.mouseClick(inc, Qt.MouseButton.LeftButton)
        assert control.value() == 1.0
        control.editor.setEnabled(True)
        control.editor.setReadOnly(True)
        assert not inc.isEnabled() and not dec.isEnabled()
        control.editor.setReadOnly(False)
        QTest.keyClick(inc, Qt.Key.Key_Space)
        assert control.value() == 1.1
        control.setValue(control.editor.maximum())
        assert not inc.isEnabled() and dec.isEnabled()
        control.setDisabled(True)
        control.setDisabled(False)
        assert not inc.isEnabled() and dec.isEnabled()
    finally:
        control.close()
        manager.apply(original)


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_toast_text_wraps_and_close_glyph_fits(mode):
    from lindoma.ui.theme import Appearance, theme_manager
    from lindoma.ui.toast import ToastWidget

    manager = theme_manager()
    original = manager.active
    toast = None
    try:
        manager.apply(Appearance(mode=mode))
        message = "Не удалось установить голос. Проверьте соединение и откройте каталог снова."
        toast = ToastWidget("Загрузка пакета", message, duration=60000)
        toast.show()
        W.QApplication.processEvents()
        label = next(l for l in toast.findChildren(W.QLabel) if l.text() == message)
        assert label.wordWrap() and label.textFormat() == Qt.TextFormat.PlainText
        assert label.fontMetrics().horizontalAdvance(message) > label.width()
        assert label.height() >= label.heightForWidth(label.width())
        button = toast.findChild(W.QPushButton)
        option = W.QStyleOptionButton()
        button.initStyleOption(option)
        content = button.style().subElementRect(W.QStyle.SubElement.SE_PushButtonContents,
                                                option, button)
        assert content.width() >= button.fontMetrics().horizontalAdvance(button.text())
        QTest.mouseMove(toast, toast.rect().center())
        # Synthetic pointer movement varies by QPA; send Leave directly to
        # verify that a dismissed/persistent timer is not left stalled.
        W.QApplication.sendEvent(toast, QEvent(QEvent.Type.Leave))
        assert toast._timer.isActive()
    finally:
        if toast:
            toast.close()
        manager.apply(original)
