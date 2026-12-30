"""A hidden native window owns the two user-assigned Windows shortcuts."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import TYPE_CHECKING

from PyQt6 import sip
from PyQt6.QtCore import QByteArray, Qt, pyqtSignal
from PyQt6.QtWidgets import QApplication, QWidget
from typing_extensions import override

from lindoma.core.hotkey_settings import CHORDS, StreamKeys, load_keys, save_keys
from lindoma.ui.i18n import tr

if TYPE_CHECKING:
    from collections.abc import Callable

    from typing_extensions import Buffer

_WM_HOTKEY = 0x0312
_NO_REPEAT = 0x4000


def _user32() -> ctypes.CDLL | None:
    if QApplication.platformName() != "windows":
        return None
    load: Callable[..., ctypes.CDLL] | None = getattr(ctypes, "WinDLL", None)
    if load is None:
        return None
    try:
        api = load("user32.dll", winmode=0x800)
        api.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        api.RegisterHotKey.restype = wintypes.BOOL
        api.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        api.UnregisterHotKey.restype = wintypes.BOOL
    except (AttributeError, OSError):
        return None
    return api


def _id(chord: str) -> int:
    modifiers, vk = CHORDS[chord]
    return modifiers << 8 | vk


class StreamHotkeys(QWidget):
    skip = pyqtSignal()
    pause = pyqtSignal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Tool)
        self.hide()
        self.api = _user32()
        self.saved = load_keys()
        self.problem = ""
        self._active = StreamKeys()
        self._held: set[str] = set()
        self._started = False

    def start(self) -> None:
        if not self._started:
            self._started = True
            if self.saved != StreamKeys():
                self.apply(self.saved)

    def apply(self, keys: StreamKeys) -> None:
        self.problem = self._apply(keys)

    def _apply(self, keys: StreamKeys) -> str:
        if self.api is None:
            return tr(
                "Глобальные клавиши недоступны на этом компьютере.",
                "Global shortcuts are unavailable on this computer.",
            )
        if keys.skip and keys.skip == keys.pause:
            return tr("Выберите разные сочетания.", "Choose different shortcuts.")
        desired = {key for key in (keys.skip, keys.pause) if key}
        if not desired <= CHORDS.keys():
            return tr(
                "Недоступная клавиша. Выберите сочетание из списка.",
                "Unsupported key. Choose a shortcut from the list.",
            )
        problem = self._reserve_and_save(self.api, keys, desired)
        if not problem:
            self._active = keys
        release_error = self._release_except({self._active.skip, self._active.pause})
        return release_error or problem

    def _reserve_and_save(self, api: ctypes.CDLL, keys: StreamKeys, desired: set[str]) -> str:
        for key in sorted(desired - self._held):
            mods, vk = CHORDS[key]
            if not api.RegisterHotKey(int(self.winId()), _id(key), mods | _NO_REPEAT, vk):
                return tr(
                    "Сочетание {0} занято или зарезервировано.",
                    "Shortcut {0} is in use or reserved.",
                ).format(key)
            self._held.add(key)
        if keys != self.saved:
            try:
                save_keys(keys)
            except OSError:
                return tr("Не удалось сохранить сочетания.", "Could not save the shortcuts.")
            self.saved = keys
        return ""

    def _release_except(self, keep: set[str]) -> str:
        for key in self._held - keep:
            if self.api is not None and self.api.UnregisterHotKey(int(self.winId()), _id(key)):
                self._held.remove(key)
        if self._held - keep:
            return tr(
                "Windows не освободила прежнюю клавишу. Повторите или выйдите из Lindoma.",
                "Windows did not release a previous shortcut. Retry or exit Lindoma.",
            )
        return ""

    def stop(self) -> None:
        self._active = StreamKeys()
        self.problem = self._release_except(set())
        self._started = False

    @override
    def nativeEvent(
        self, event_type: QByteArray | Buffer, message: sip.voidptr | None, /
    ) -> tuple[bool, sip.voidptr]:
        if event_type == b"windows_generic_MSG" and message is not None and self._held:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == _WM_HOTKEY and self._dispatch(msg.wParam, msg.lParam):
                return True, sip.voidptr(0)
        return False, sip.voidptr(0)

    def _dispatch(self, identifier: int, packed: int) -> bool:
        for key, signal in ((self._active.skip, self.skip), (self._active.pause, self.pause)):
            if key and _id(key) == identifier:
                mods, vk = CHORDS[key]
                if packed == (vk << 16 | mods):
                    signal.emit()
                    return True
        return False
