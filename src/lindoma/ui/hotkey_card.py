"""Edit both global shortcuts without grabbing any keys during selection."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtWidgets import QComboBox, QPushButton

from lindoma.core.hotkey_settings import CHORDS, StreamKeys
from lindoma.ui.cards import Card, caption, label, name_widget
from lindoma.ui.i18n import tr

if TYPE_CHECKING:
    from lindoma.ui.stream_hotkeys import StreamHotkeys

HOTKEY_TITLES = {
    "hotkey-skip": ("Клавиша: пропустить реплику", "Shortcut: skip current message"),
    "hotkey-pause": ("Клавиша: пауза / продолжить", "Shortcut: pause / resume"),
}


class HotkeyCard(Card):
    def __init__(self, hotkeys: StreamHotkeys | None) -> None:
        super().__init__(tr("Глобальные клавиши", "Global shortcuts"))
        self.hotkeys = hotkeys
        available = hotkeys is not None and hotkeys.api is not None
        keys = hotkeys.saved if hotkeys else StreamKeys()
        self.skip = self._choice("hotkey-skip", keys.skip)
        self.pause = self._choice("hotkey-pause", keys.pause)
        self.apply = QPushButton(tr("Применить клавиши", "Apply shortcuts"))
        self.apply.clicked.connect(self._save)
        for widget in (self.skip, self.pause, self.apply):
            widget.setEnabled(available)
        self.body.addWidget(self.apply)
        text = (
            tr(
                "Сочетания заняты, пока открыта Lindoma, в том числе вне эфира. "
                "F12 зарезервирована Windows.",
                "Shortcuts are reserved while Lindoma is open, even off stream. "
                "Windows reserves F12.",
            )
            if available
            else tr(
                "Требуется Windows с поддержкой глобальных клавиш.",
                "Requires Windows global shortcut support.",
            )
        )
        self.status = label((hotkeys.problem if hotkeys else "") or text, "muted")
        self.body.addWidget(self.status)

    def _choice(self, name: str, selected: str) -> QComboBox:
        box = QComboBox()
        name_widget(box, name)
        box.addItem(tr("Не назначено", "Unassigned"), "")
        for key in CHORDS:
            box.addItem(key, key)
        box.setCurrentIndex(max(0, box.findData(selected)))
        self.body.addWidget(caption(tr(*HOTKEY_TITLES[name]), box))
        self.body.addWidget(box)
        return box

    def _save(self) -> None:
        if self.hotkeys is not None:
            self.hotkeys.apply(
                StreamKeys(str(self.skip.currentData()), str(self.pause.currentData()))
            )
            self.status.setText(self.hotkeys.problem or tr("Применено.", "Applied."))
