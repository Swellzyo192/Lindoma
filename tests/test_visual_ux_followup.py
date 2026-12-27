"""Small-screen and state-specific checks with Qt's real layout and painting."""
from unittest.mock import Mock

import pytest

W = pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPalette

from lindoma.ui.theme import Appearance, current_palette, theme_manager


@pytest.fixture
def window(monkeypatch, tmp_path):
    from lindoma.core import audio_devices
    from lindoma.core.runtime import SimpleModeController
    from lindoma.ui.main_window import MainWindow
    from lindoma.ui.simple_mode import SimpleModeWindow

    for name in ("list_voices", "warm_voice"):
        monkeypatch.setattr(SimpleModeController, name, lambda *a, **k: [])
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda *a, **k: [])
    monkeypatch.setattr(SimpleModeWindow, "_refresh_twitch_status", lambda *a: None)
    reg = Mock(languages=[], available_sources=[])
    reg.get_all_voices.return_value = reg.filter_voices.return_value = []
    w = MainWindow(reg, settings_path=tmp_path / "settings.json")
    w.show()
    yield w
    w.close()


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_tab_scrollers_have_rendered_arrows(theme):
    """Qt still reports the correct arrowType when QSS erases its pixels."""
    app = W.QApplication.instance()
    theme_manager().apply(Appearance(theme, "mint"))
    tabs = W.QTabWidget()
    tabs.setDocumentMode(True)
    for title in ("Озвучка трансляции", "Тестовый чат", "Библиотека голосов", "Каталог", "История озвучки"):
        tabs.addTab(W.QWidget(), title)
    tabs.resize(440, 160)
    tabs.show()
    for i, name in [(0, "ScrollRightButton"), (tabs.count() - 1, "ScrollLeftButton")]:
        tabs.setCurrentIndex(i)
        app.processEvents()
        button = tabs.tabBar().findChild(W.QToolButton, name)
        assert button.isVisible() and button.isEnabled()
        arrow = button.arrowType()
        assert arrow != Qt.ArrowType.NoArrow
        before = button.grab().toImage()
        button.setArrowType(Qt.ArrowType.NoArrow)
        after = button.grab().toImage()
        button.setArrowType(arrow)
        assert sum(before.pixel(x, y) != after.pixel(x, y)
                   for x in range(2, before.width() - 2)
                   for y in range(2, before.height() - 2)) >= 6
    tabs.close()


def test_auth_actions_follow_phase_and_replace_expired_code(monkeypatch):
    from lindoma.ui import simple_mode
    dialog = simple_mode.TwitchSetupDialog()
    dialog.show()
    def no_device():
        assert all(w.isHidden() for w in (dialog._ttl, dialog._copy_button, dialog._code_label))
    no_device()
    assert dialog._browser_button.isHidden()
    monkeypatch.setattr(dialog, "_open_browser", lambda: None)
    dialog.show_authorization("fixture", "fixture")
    no_device()
    assert dialog._browser_button.isVisible() and dialog._browser_button.isEnabled()
    url = "https://www.twitch.tv/activate"
    dialog.show_code("ABC123", url, 60)
    assert all(w.isVisible() for w in (dialog._ttl, dialog._copy_button, dialog._code_label, dialog._browser_button))
    monkeypatch.setattr(simple_mode.QApplication, "clipboard", Mock(return_value=Mock()))
    dialog._copy_code()
    assert dialog._copy_button.text() == simple_mode.tr("Код скопирован", "Code copied")
    dialog.show_code("NEW456", url)
    assert dialog._ttl.isHidden() and not dialog._clock.isActive()
    assert dialog._copy_button.text() == simple_mode.tr("Скопировать код", "Copy code")
    dialog.show_code("NEW456", url, 1)
    dialog._expires = simple_mode.time.monotonic() - 1
    dialog._tick()
    assert dialog._code_label.isHidden() and not dialog._code and dialog._browser_button.isHidden()
    assert dialog._ttl.isVisible() and "0:00" not in dialog._ttl.text()
    dialog.show_error("offline")
    no_device()
    assert dialog._browser_button.isHidden()
    dialog.mark_done()
    no_device()
    assert dialog._browser_button.isHidden()
    dialog.close()


def test_error_status_retints_but_explicit_custom_color_remains(window):
    app = W.QApplication.instance()
    tm = theme_manager()
    window._session_status("synthetic", "error")
    for mode in ("light", "dark"):
        tm.apply(Appearance(mode, "mint"))
        app.processEvents()
        assert window.status_label.palette().color(QPalette.ColorRole.WindowText).name() == current_palette().ERROR.lower()
        assert current_palette().ERROR.lower() in window._status_dot.styleSheet().lower()
    window.set_status("custom", "#2475ab")
    tm.apply(Appearance("light", "mint"))
    app.processEvents()
    assert window.status_label.palette().color(QPalette.ColorRole.WindowText).name() == "#2475ab"


def test_compact_bound_connections_keeps_account_controls_reachable(window):
    app = W.QApplication.instance()
    window._open_accounts()
    settings = window._appearance_window
    pane, stream = settings.connections, window._simple_window
    stream._auth_source, stream._account_configured, stream._auth_offline = "windows_vault", True, True
    stream._sync_controls()
    pane.network_hint.show()
    settings.resize(520, 390)
    for _ in range(4):
        app.processEvents()
    assert settings.height() <= 390 and settings.width() <= 520
    assert settings.category == "chat" and pane.network_hint.isVisible()
    assert settings.active_scroll.widget().isAncestorOf(pane)
    scroll, control = settings.active_scroll, stream._forget_account
    assert control.isVisible() and scroll.widget().isAncestorOf(control)
    assert scroll.horizontalScrollBar().maximum() == 0
    scroll.ensureWidgetVisible(control, 0, 0)
    app.processEvents()
    assert scroll.viewport().rect().contains(control.mapTo(scroll.viewport(), control.rect().center()))
    settings.close()
