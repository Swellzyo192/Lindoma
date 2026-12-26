"""Explicit, keyboard-accessible speed controls for the desktop UI."""
from __future__ import annotations

from collections.abc import Callable
from typing import cast
from PyQt6.QtWidgets import QSlider

from lindoma.ui.i18n import tr

from PyQt6.QtCore import QEvent, QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import QAbstractSpinBox, QDoubleSpinBox, QHBoxLayout, QToolButton, QWidget

def _speed_hint() -> str:
    return tr('Темп: от 0,50× до 2,00×; 1,00× — обычная скорость. Silero использует ближайший поддерживаемый темп.', 'Rate: 0.50× to 2.00×; 1.00× is normal. Silero uses the nearest supported rate.')


class _RateStateWatcher(QObject):
    """External buttons must not bypass a disabled/read-only rate editor."""

    def __init__(self, editor: QDoubleSpinBox | QSlider, update: Callable[[float], None]) -> None:
        super().__init__(editor)
        self._update = update

    def eventFilter(self, obj: QObject | None, event: QEvent | None) -> bool:
        if event.type() in (QEvent.Type.EnabledChange, QEvent.Type.ReadOnlyChange):
            self._update(cast(QDoubleSpinBox | QSlider, obj).value())
        return False


def speed_row(editor: QDoubleSpinBox | QSlider, *, percent_slider: bool=False, accessible_name: str | None=None, parent: QWidget | None=None) -> QWidget:
    """Frame an existing percent slider or rate editor with labelled step actions.

    Only the editor owns the rate; button clicks take the same change/persistence
    path as keyboard, drag, text input and restoration of saved preferences.
    """
    accessible_name = accessible_name or tr("Скорость речи", "Speech rate")
    row = QWidget(parent)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    minus, plus = QToolButton(row), QToolButton(row)
    delta = 10 if percent_slider else 0.1
    for button, symbol, verb, sign in ((minus, "−", tr('Медленнее', 'Slower'), -1), (plus, "+", tr('Быстрее', 'Faster'), 1)):
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        button.setText(symbol)
        button.setProperty("role", "numberStep")
        button.setObjectName("speed_slower" if sign == -1 else "speed_faster")
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.setAccessibleName(f"{accessible_name}: {verb.lower()}")
        help_text = tr('{v0} на 0,10× (10 процентных пунктов).', '{v0} by 0.10× (10 percentage points).').format(v0=verb)
        button.setToolTip(help_text)
        button.setAccessibleDescription(help_text)
        def step(_checked: bool = False, direction: int = sign) -> None:
            # A percent slider has integer steps; the multiplier editor accepts floats.
            if percent_slider:
                cast(QSlider, editor).setValue(cast(int, editor.value() + direction * delta))
            else:
                cast(QDoubleSpinBox, editor).setValue(editor.value() + direction * delta)
        button.clicked.connect(step)
    editor.setAccessibleName(accessible_name)
    editor.setAccessibleDescription(_speed_hint())
    editor.setToolTip(_speed_hint())
    layout.addWidget(minus)
    layout.addWidget(editor, 1)
    layout.addWidget(plus)
    row.setFocusProxy(editor)

    def sync(value: float) -> None:
        editable = editor.isEnabled() and not (
            isinstance(editor, QAbstractSpinBox) and editor.isReadOnly()
        )
        minus.setEnabled(editable and value > editor.minimum())
        plus.setEnabled(editable and value < editor.maximum())

    editor.installEventFilter(_RateStateWatcher(editor, sync))
    editor.valueChanged.connect(sync)
    sync(editor.value())
    return row


class SpeedControl(QWidget):
    """Editable multiplier with explicit −/+ actions, for preview and test chat."""
    valueChanged = pyqtSignal(float)

    def __init__(self, parent: QWidget | None=None, *, accessible_name: str | None=None) -> None:
        super().__init__(parent)
        self.editor = QDoubleSpinBox()
        self.editor.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.editor.setDecimals(2)
        self.editor.setRange(0.5, 2.0)
        self.editor.setSingleStep(0.1)
        self.editor.setSuffix("×")
        self.editor.setValue(1.0)
        self.editor.setKeyboardTracking(False)
        self.editor.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.editor.valueChanged.connect(self.valueChanged)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(speed_row(self.editor, accessible_name=accessible_name, parent=self))
        self.setFocusProxy(self.editor)

    def value(self) -> float:
        return self.editor.value()

    def setValue(self, value: float) -> None:
        self.editor.setValue(value)
