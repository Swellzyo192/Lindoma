"""Buttons and captions of the speech rate controls."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QSlider, QToolButton, QWidget

from lindoma.ui.cards import name_widget
from lindoma.ui.i18n import tr

if TYPE_CHECKING:
    from collections.abc import Callable


_STEP = 10


def rate_slider() -> QSlider:
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(50, 200)
    slider.setValue(100)
    return slider


def _step_button(name: str, symbol: str, hint: str, step: Callable[[], None]) -> QToolButton:
    button = QToolButton()
    name_widget(button, name)
    button.setText(symbol)
    button.setToolTip(hint)
    button.setAccessibleName(hint)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    button.clicked.connect(step)
    return button


def speed_row(editor: QWidget, slower: Callable[[], None], faster: Callable[[], None]) -> QWidget:
    """Put slower and faster buttons around a slider or a number field."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    layout.addWidget(_step_button("speed_slower", "−", tr("Медленнее", "Slower"), slower))
    layout.addWidget(editor, 1)
    layout.addWidget(_step_button("speed_faster", "+", tr("Быстрее", "Faster"), faster))
    return row


def rate_row(slider: QSlider) -> QWidget:
    return speed_row(
        slider,
        lambda: slider.setValue(slider.value() - _STEP),
        lambda: slider.setValue(slider.value() + _STEP),
    )


def rate_text(percent: int) -> str:
    """Format 150 as "1,50× (150%)"."""
    rate = f"{percent / 100:.2f}".replace(".", tr(",", "."))
    return f"{rate}× ({percent}%)"
