"""Desktop entrypoint owns one real visible shell and the shared voice catalog."""
import pytest

Qt = pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")


@pytest.fixture(scope="module")
def qapp():
    return Qt.QApplication.instance() or Qt.QApplication([])


def test_portable_entrypoint_uses_one_window(qapp, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QMainWindow
    from lindoma.ui.app import LindomaApp
    from lindoma.user_paths import UserDataPaths
    from lindoma.portable import DependencyChecker
    monkeypatch.setenv("LINDOMA_EDGE_CATALOG_REFRESH", "0")
    monkeypatch.setattr(DependencyChecker, "check_python_packages", lambda *a, **k: [])
    up = UserDataPaths(tmp_path, portable=True)
    win = LindomaApp(user_paths=up)
    win.show()
    qapp.processEvents()
    assert win.isVisible() and win.windowOpacity() == 1.0
    assert not isinstance(win.centralWidget(), QMainWindow)
    assert not win.windowIcon().isNull()
    assert win._user_paths is up
    for page in (win.workspace, win.catalog_page):
        index = win.tabs.indexOf(page)
        assert index >= 0 and win.tabs.isTabEnabled(index)
    win.close()


def test_missing_dependency_is_not_an_empty_window(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from lindoma.ui.app import LindomaApp, GuiStartupError
    from lindoma.user_paths import UserDataPaths
    from lindoma.portable import DependencyChecker
    missing = SimpleNamespace(name="PyQt6", status=SimpleNamespace(value="missing"))
    monkeypatch.setattr(DependencyChecker, "check_python_packages", lambda *a, **k: [missing])
    with pytest.raises(GuiStartupError, match="PyQt6"):
        LindomaApp(user_paths=UserDataPaths(tmp_path, portable=True))


def test_no_alternate_model_download_from_shell():
    from lindoma.ui import app
    assert not hasattr(app, "DownloadWorker") and not hasattr(app, "ModelManagerDialog")
