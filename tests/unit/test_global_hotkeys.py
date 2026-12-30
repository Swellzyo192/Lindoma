"""Chosen Windows shortcuts use the existing controls; no real keyboard is captured in tests."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")
from PyQt6 import sip
from PyQt6.QtCore import QByteArray, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from lindoma.core.hotkey_settings import CHORDS, StreamKeys, load_keys, save_keys
from lindoma.core.language import use_language
from lindoma.core.runtime import PendingMessage
from lindoma.core.settings_store import read_settings
from lindoma.ui import stream_hotkeys
from lindoma.ui.hotkey_card import HotkeyCard
from lindoma.ui.lazy_page import LazyPage
from lindoma.ui.main_window import MainWindow
from lindoma.user_paths import current

if TYPE_CHECKING:
    from collections.abc import Callable

    from PyQt6.QtWidgets import QWidget

    from lindoma.ui.stream_hotkeys import StreamHotkeys


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    api = MagicMock()
    api.RegisterHotKey.return_value = True
    api.UnregisterHotKey.return_value = True
    monkeypatch.setattr(stream_hotkeys, "_user32", lambda: api)
    return api


def _card(main: MainWindow) -> HotkeyCard:
    main.show()
    main.settings_button.click()
    QApplication.processEvents()
    dialog = main._settings_window
    assert dialog is not None
    dialog.resize(460, 580)
    dialog.section_list.setCurrentRow(3)
    card = dialog.findChild(HotkeyCard)
    assert card is not None
    return card


def _configure(card: HotkeyCard, skip: str, pause: str) -> None:
    for box, value in ((card.skip, skip), (card.pause, pause)):
        index = box.findData(value)
        assert index >= 0
        box.setCurrentIndex(index)
    card.apply.click()


def _message(keys: StreamHotkeys, chord: str, *, kind: int = 0x0312) -> bool:
    mods, key = CHORDS[chord]
    msg = wintypes.MSG()
    msg.message = kind
    msg.wParam = mods << 8 | key
    msg.lParam = key << 16 | mods
    handled, _ = keys.nativeEvent(
        QByteArray(b"windows_generic_MSG"), sip.voidptr(ctypes.addressof(msg))
    )
    return handled


@pytest.mark.parametrize("old", [None, b'{"voice": "saved"}'])
def test_unassigned_reserves_nothing_and_does_not_write(api: MagicMock, old: bytes | None) -> None:
    path = current().settings_file
    if old is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(old)
    main = MainWindow(MagicMock())
    main.hotkeys.start()
    assert load_keys() == StreamKeys()
    assert (path.read_bytes() if path.exists() else None) == old
    api.RegisterHotKey.assert_not_called()
    api.UnregisterHotKey.assert_not_called()


@pytest.mark.parametrize(
    ("language", "query"), [("ru", "горячая клавиша"), ("en", "global shortcut")]
)
def test_apply_from_settings_and_find_real_controls(
    api: MagicMock, language: str, query: str
) -> None:
    main = MainWindow(MagicMock())
    use_language(language)
    card = _card(main)
    dialog = main._settings_window
    assert dialog is not None
    dialog.search.field.setText(query)
    matches = dialog.search._matches
    assert {item.control for item in matches} == {"hotkey-skip", "hotkey-pause"}
    chosen = next(item for item in matches if item.control == "hotkey-pause")
    dialog.search.results.setCurrentRow(matches.index(chosen))
    key_click = cast("Callable[[QWidget, Qt.Key], None]", QTest.keyClick)
    key_click(dialog.search.field, Qt.Key.Key_Return)
    QApplication.processEvents()
    assert card.pause.hasFocus()
    assert card.skip.isVisibleTo(dialog)
    assert card.pause.isVisibleTo(dialog)
    page = dialog.pages.currentWidget()
    assert isinstance(page, LazyPage)
    scrollbar = page.horizontalScrollBar()
    assert scrollbar is not None
    assert scrollbar.maximum() == 0
    assert card.width() >= card.minimumSizeHint().width()
    assert card.skip.currentData() == card.pause.currentData() == ""
    card.skip.setCurrentIndex(card.skip.findData("Ctrl+F7"))
    api.RegisterHotKey.assert_not_called()
    _configure(card, "Ctrl+F7", "F8")
    assert load_keys() == StreamKeys("Ctrl+F7", "F8")
    assert api.RegisterHotKey.call_count == 2
    assert sorted((c.args[2], c.args[3]) for c in api.RegisterHotKey.call_args_list) == [
        (0x4000, 0x77),
        (0x4002, 0x76),
    ]
    card.apply.click()
    assert api.RegisterHotKey.call_count == 2
    main.close()
    assert api.UnregisterHotKey.call_count == 2


def test_reassign_swap_clear_restore_and_unrelated_settings(api: MagicMock) -> None:
    path = current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"voice":"keep"}')
    main = MainWindow(MagicMock())
    card = _card(main)
    _configure(card, "F8", "F9")
    _configure(card, "F9", "F8")
    assert api.RegisterHotKey.call_count == 2
    assert not api.UnregisterHotKey.called
    _configure(card, "F10", "")
    assert api.RegisterHotKey.call_count == 3
    assert api.UnregisterHotKey.call_count == 2
    assert read_settings(path)["voice"] == "keep"
    assert not _message(main.hotkeys, "F9")
    main.close()
    assert api.UnregisterHotKey.call_count == 3
    main2 = MainWindow(MagicMock())
    second = _card(main2)
    assert second.skip.currentData() == "F10"
    assert api.RegisterHotKey.call_count == 4
    _configure(second, "", "")
    assert load_keys() == StreamKeys()
    assert api.UnregisterHotKey.call_count == 4
    main2.close()


@pytest.mark.parametrize("language", ["en", "ru"])
def test_conflict_keeps_previous_keys_and_rolls_back_partial_reservation(
    api: MagicMock, language: str
) -> None:
    main = MainWindow(MagicMock())
    use_language(language)
    card = _card(main)
    _configure(card, "F8", "F9")
    original = current().settings_file.read_bytes()
    # F10 is available; F11 is already used by another app.
    api.RegisterHotKey.side_effect = [True, False]
    _configure(card, "F10", "F11")
    assert "F11" in card.status.text()
    assert ("in use" if language == "en" else "занято") in card.status.text()
    assert api.UnregisterHotKey.call_count == 1
    assert current().settings_file.read_bytes() == original
    assert _message(main.hotkeys, "F8")
    assert not _message(main.hotkeys, "F10")
    _configure(card, "F7", "F7")
    assert ("different" if language == "en" else "разные") in card.status.text()
    assert api.RegisterHotKey.call_count == 4
    main.close()


def test_save_failure_keeps_previous_shortcut_and_data(
    api: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    main = MainWindow(MagicMock())
    card = _card(main)
    _configure(card, "F6", "")
    before = current().settings_file.read_bytes()
    monkeypatch.setattr(stream_hotkeys, "save_keys", MagicMock(side_effect=OSError))
    _configure(card, "F7", "F8")
    assert "сохранить" in card.status.text()
    assert current().settings_file.read_bytes() == before
    assert _message(main.hotkeys, "F6")
    assert not _message(main.hotkeys, "F7")
    assert api.UnregisterHotKey.call_count == 2
    main.close()


def test_release_failure_is_visible_inert_and_retried(api: MagicMock) -> None:
    main = MainWindow(MagicMock())
    card = _card(main)
    _configure(card, "F6", "")
    api.UnregisterHotKey.side_effect = [False, True]
    _configure(card, "", "")
    assert "не освободила" in card.status.text()
    assert not _message(main.hotkeys, "F6")
    card.apply.click()
    assert api.UnregisterHotKey.call_count == 2
    assert not main.hotkeys.problem
    main.close()


def test_saved_unavailable_key_is_visible_and_inert(api: MagicMock) -> None:
    save_keys(StreamKeys("F12", "F8"))
    main = MainWindow(MagicMock())
    card = _card(main)
    assert "Недоступная клавиша" in card.status.text()
    assert not api.RegisterHotKey.called
    assert load_keys() == StreamKeys("F12", "F8")
    _configure(card, "F7", "F8")
    assert api.RegisterHotKey.call_count == 2
    main.close()


def test_unsupported_platform_shows_explanation_without_local_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(stream_hotkeys, "_user32", lambda: None)
    main = MainWindow(MagicMock())
    card = _card(main)
    assert "Windows" in card.status.text()
    assert not card.apply.isEnabled()
    assert not card.skip.isEnabled()
    assert not card.pause.isEnabled()
    assert not _message(main.hotkeys, "F6")
    main.close()


def test_global_shortcuts_use_the_enabled_queue_buttons(api: MagicMock) -> None:
    main = MainWindow(MagicMock())
    card = _card(main)
    ctrl = MagicMock(running=True, paused=False)
    ctrl.pending_messages = []
    ctrl.drop_counts = {}
    ctrl.sound_delay_s = None
    ctrl.inflight_message = PendingMessage(message_id="current", user="a", message="one")
    ctrl.active_message_id = "current"
    main.queue_panel.set_controller(ctrl)
    main.queue_panel.set_controls_enabled(True)
    _configure(card, "F7", "Ctrl+F8")
    assert not _message(main.hotkeys, "F7", kind=0x0100)
    assert _message(main.hotkeys, "F7")
    assert _message(main.hotkeys, "F7")
    ctrl.skip.assert_called_once_with("current")
    assert _message(main.hotkeys, "Ctrl+F8")
    ctrl.pause.assert_called_once()
    ctrl.paused = True
    assert _message(main.hotkeys, "Ctrl+F8")
    ctrl.resume.assert_called_once()
    main.queue_panel.set_controls_enabled(False)
    assert _message(main.hotkeys, "Ctrl+F8")
    ctrl.resume.assert_called_once()
    assert api.RegisterHotKey.call_count == 2
    main.close()


def test_windows_api_uses_pointer_sized_handle_and_int_key_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    load = MagicMock()
    monkeypatch.setattr(QApplication, "platformName", lambda: "windows")
    monkeypatch.setattr(ctypes, "WinDLL", load, raising=False)
    assert stream_hotkeys._user32() is load.return_value
    load.assert_called_once_with("user32.dll", winmode=0x800)
    user32 = load.return_value
    assert user32.RegisterHotKey.argtypes == [
        wintypes.HWND,
        ctypes.c_int,
        wintypes.UINT,
        wintypes.UINT,
    ]
    assert user32.UnregisterHotKey.argtypes == [wintypes.HWND, ctypes.c_int]
    assert user32.RegisterHotKey.restype == user32.UnregisterHotKey.restype == wintypes.BOOL


def test_registration_flags_are_not_message_modifiers(api: MagicMock) -> None:
    main = MainWindow(MagicMock())
    main.hotkeys.apply(StreamKeys("Ctrl+F7", "F8"))
    api.RegisterHotKey.assert_any_call(int(main.hotkeys.winId()), 0x276, 0x4002, 0x76)
    assert main.hotkeys._dispatch(0x276, 0x00760002)
    assert not main.hotkeys._dispatch(0x276, 0x00764002)
    assert not main.hotkeys._dispatch(0x276, 0x00770002)
    assert not main.hotkeys._dispatch(0x277, 0x00760002)
    main.hotkeys.stop()
    assert not _message(main.hotkeys, "Ctrl+F7")
    main.close()
