"""Visible +/- actions around a native numeric editor with one source of truth."""

from __future__ import annotations

from collections.abc import Callable
from PyQt6.QtCore import QObject
from PyQt6.QtWidgets import QSpinBox, QDoubleSpinBox, QFormLayout

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import QAbstractSpinBox, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QWidget

from lindoma.ui.i18n import tr


class NumberStepper(QWidget):
    """Keep the spinbox's validator, keyboard, locale, step and value signals."""
    def __init__(self, editor: QSpinBox | QDoubleSpinBox, label: str) -> None:
        super().__init__()
        self.editor = editor
        editor.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        editor.setAccessibleName(label)
        editor.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setFocusProxy(editor)
        self.minus = self._button("−", tr("Уменьшить", "Decrease"), label, editor.stepDown)
        self.plus = self._button("+", tr("Увеличить", "Increase"), label, editor.stepUp)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        for widget, stretch in ((self.minus, 0), (editor, 1), (self.plus, 0)):
            row.addWidget(widget, stretch)
        QWidget.setTabOrder(self.minus, editor)
        QWidget.setTabOrder(editor, self.plus)
        editor.valueChanged.connect(self.sync)
        editor.installEventFilter(self)
        self.sync()

    def _button(self, symbol: str, verb: str, label: str, action: Callable[[], None]) -> QToolButton:
        button = QToolButton(self)
        button.setProperty("role", "numberStep")
        button.setText(symbol)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        description = f"{verb}: {label}"
        button.setAccessibleName(description)
        button.setToolTip(description)
        button.setAutoRepeat(True)
        button.clicked.connect(action)
        return button

    def sync(self, *_: object) -> None:
        editable = self.editor.isEnabled() and not self.editor.isReadOnly()
        value = self.editor.value()
        self.minus.setEnabled(editable and value > self.editor.minimum())
        self.plus.setEnabled(editable and value < self.editor.maximum())

    def eventFilter(self, obj: QObject | None, event: QEvent | None) -> bool:
        if obj is self.editor and event.type() in (
            QEvent.Type.EnabledChange, QEvent.Type.ReadOnlyChange, QEvent.Type.Show,
        ):
            self.sync()
        return super().eventFilter(obj, event)


def add_number_row(form: QFormLayout, label: str, editor: QSpinBox | QDoubleSpinBox) -> NumberStepper:
    """Keep label buddies attached to the actual editor, not the action row."""
    caption = QLabel(label)
    caption.setWordWrap(True)
    caption.setBuddy(editor)
    row = NumberStepper(editor, label)
    form.addRow(caption, row)
    return row
