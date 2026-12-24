"""Use actual Qt widgets: manual dismissal, timeout and parent destruction."""

import pytest

QtW = pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtCore import Qt, QEvent
from PyQt6.QtCore import QEventLoop, QTimer


def wait_ms(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


from lindoma.ui.toast import (
    ToastManager,
    ToastType,
    show_info,
    show_success,
    show_warning,
    show_error,
)


@pytest.fixture(scope="module")
def qapp():
    return QtW.QApplication.instance() or QtW.QApplication([])


def test_dismiss_button_is_accessible_and_removes_toast(qapp):
    parent = QtW.QWidget()
    mgr = ToastManager()
    toast = mgr.show("Голос", "Установлен", ToastType.SUCCESS, 10000, parent=parent)
    assert mgr.active_count == 1
    button = toast.findChild(QtW.QPushButton)
    assert button.accessibleName() == "Закрыть уведомление"
    button.click()
    wait_ms(350)
    assert mgr.active_count == 0
    assert not mgr._toasts and mgr._y_offset == 0
    parent.close()


def test_timeout_and_parent_deletion(qapp):
    parent = QtW.QWidget()
    mgr = ToastManager()
    mgr.show("Ок", "<b>буквальный текст</b>", duration=10, parent=parent)
    wait_ms(400)
    assert not mgr._toasts
    toast = mgr.show("Ок", "<b>буквальный текст</b>", duration=10000, parent=parent)
    labels = toast.findChildren(QtW.QLabel)
    assert any(
        label.text() == "<b>буквальный текст</b>" and label.textFormat() == Qt.TextFormat.PlainText
        for label in labels
    )
    parent.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not mgr._toasts


@pytest.mark.parametrize(
    "send,kind",
    [
        (show_info, ToastType.INFO),
        (show_success, ToastType.SUCCESS),
        (show_warning, ToastType.WARNING),
        (show_error, ToastType.ERROR),
    ],
)
def test_helper_routes_to_manager(qapp, monkeypatch, send, kind):
    from unittest.mock import Mock
    from lindoma.ui import toast

    mgr = Mock()
    monkeypatch.setattr(toast, "_manager", mgr)
    send("Заголовок", "Текст")
    assert mgr.show.call_args.args[2] == kind
