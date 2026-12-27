"""QueuePanel — message queue UI with card-style items and smooth animations."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, QSize, Qt, QTimer
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)
from PyQt6.QtWidgets import QWidget as QtWidget
from typing_extensions import override

from lindoma.core.message_filters import skip_reason
from lindoma.ui.cards import caption, label
from lindoma.ui.i18n import tr
from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.style_state import set_style_state

if TYPE_CHECKING:
    from collections.abc import Callable

    from PyQt6.QtGui import QMouseEvent

    from lindoma.core.runtime import PendingMessage, SimpleModeController

_SHOWN_REASONS = 2
_LIST_HEIGHT = 96


def _card_key(message: object) -> tuple[str, ...]:
    """Identify a message by its ID and by everything its card displays.

    Messages without an ID may share a key; their cards look the same, so any
    of them can stand for any other.
    """
    shown = ("message_id", "platform", "user", "message", "is_subscriber", "is_vip", "is_mod")
    return tuple(str(getattr(message, name, "")) for name in shown)


class QueueCard(QtWidget):
    """A single queue item card with platform badge and status."""

    def __init__(self, message: object, is_current: bool = False, parent=None):
        super().__init__(parent)
        self._msg = message
        self.key = _card_key(message)
        self._is_current = is_current
        self.setObjectName("queueCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumHeight(56)
        self._setup_ui()
        self._apply_style()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(2)
        meta = QHBoxLayout()
        meta.setSpacing(7)
        badge = plain(QLabel(str(self._msg.platform).upper()))
        badge.setProperty("role", "accent")
        badge.setObjectName("queuePlatformBadge")
        meta.addWidget(badge)
        author = plain(QLabel(str(self._msg.user)))
        author.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        author.setToolTip(tooltip(str(self._msg.user)))
        meta.addWidget(author, 1)
        self._status_icon = plain(QLabel())
        meta.addWidget(self._status_icon)
        layout.addLayout(meta)
        self._body = plain(QLabel(str(self._msg.message)))
        self._body.setWordWrap(True)
        self._body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._body.setToolTip(tooltip(str(self._msg.message)))
        layout.addWidget(self._body)
        self.setAccessibleName(f"{self._msg.platform}, {self._msg.user}: {self._msg.message}")

    def row_height(self, available: int) -> int:
        line = self._body.fontMetrics().lineSpacing()
        height = self._body.heightForWidth(max(60, available - 28))
        return max(
            56, self._status_icon.sizeHint().height() + 11 + min(line * 3, max(line, height))
        )

    def _apply_style(self):
        role = (
            tr("Подписчик", "Subscriber")
            if self._msg.is_subscriber
            else "VIP"
            if self._msg.is_vip
            else tr("Модератор", "Moderator")
            if self._msg.is_mod
            else ""
        )
        self._status_icon.setText(tr("Озвучивается", "Speaking") if self._is_current else role)
        set_style_state(self._status_icon, "role", "success" if self._is_current else "muted")
        set_style_state(self, "active", self._is_current)

    def set_current(self, current: bool):
        self._is_current = current
        self._apply_style()


def _drop_text(reason: str) -> str:
    texts = {
        "queue_full": tr("очередь переполнена", "the queue is full"),
        "stale": tr("устарели", "too old"),
        "skipped": tr("пропущены вручную", "skipped by hand"),
        "failed": tr("ошибка озвучки", "speech error"),
    }
    return texts.get(reason) or skip_reason(reason)


def _delay_text(delay_s: float | None) -> str:
    if delay_s is None:
        return ""
    text = tr("От сообщения до звука: {0} с", "From message to sound: {0} s")
    return text.format(f"{delay_s:.1f}".replace(".", tr(",", ".")))


def _drops_text(drops: dict[str, int], shown: int) -> str:
    """Name the most frequent reasons."""
    if not drops:
        return ""
    common_first = sorted(drops.items(), key=lambda drop: -drop[1])
    reasons = [f"{_drop_text(reason)}: {count}" for reason, count in common_first[:shown]]
    if len(drops) > shown:
        reasons.append("…")
    text = tr("Не озвучено: {0} ({1})", "Not spoken: {0} ({1})")
    return text.format(sum(drops.values()), ", ".join(reasons))


class _SkipButton(QPushButton):
    def __init__(self, text: str, target: Callable[[], str | None]) -> None:
        super().__init__(text)
        self._resolve = target
        self._target: str | None = None
        self._mouse_held = False
        self.pressed.connect(self._capture)

    def _capture(self) -> None:
        if not self._mouse_held:
            self._target = self._resolve()

    def take_target(self) -> str | None:
        target, self._target = self._target, None
        return target

    @override
    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            # Qt emits pressed again when a held mouse re-enters the button.
            self._target = self._resolve()
            self._mouse_held = True
        super().mousePressEvent(event)

    @override
    def mouseDoubleClickEvent(self, event: QMouseEvent | None) -> None:
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            self.take_target()
            self.setDown(False)
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        try:
            super().mouseReleaseEvent(event)
        finally:
            if event is not None and event.button() == Qt.MouseButton.LeftButton:
                self._mouse_held = False
                self.take_target()

    @override
    def event(self, event: QEvent | None) -> bool:
        if event is not None:
            kind = event.type()
            if kind in (
                QEvent.Type.FocusOut,
                QEvent.Type.Hide,
                QEvent.Type.WindowDeactivate,
                QEvent.Type.UngrabMouse,
            ) or (kind == QEvent.Type.EnabledChange and not self.isEnabled()):
                self._mouse_held = False
                self.take_target()
        return super().event(event)


class QueuePanel(QWidget):
    """Message queue display with playback controls."""

    def __init__(self, registry, controller=None):
        super().__init__()
        self._registry = registry
        self._messages: list[PendingMessage] = []
        self._is_playing = False
        self._current_index = -1
        self._volume = 1.0
        self._controller: SimpleModeController | None = controller
        self._controls_allowed = True
        self._inflight_id: str | None = None
        self._skip_requested_id: str | None = None
        self._controller_timer = None
        self._controller_sig = None
        self._setup_ui()
        self._render_queue()
        self._update_controls()
        if controller is not None:
            self.set_controller(controller)

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.status_label = plain(QLabel(tr("Очередь пуста", "The queue is empty")))
        self.status_label.setProperty("role", "muted")
        layout.addWidget(self.status_label)
        self.stats = plain(label("", "muted"))
        self.stats.hide()
        layout.addWidget(self.stats)

        self._queue_list = QListWidget(self)
        self._queue_list.setObjectName("queue-list")
        self._queue_list.setMinimumHeight(_LIST_HEIGHT)
        self._queue_list.setAccessibleName(tr("Сообщения в очереди", "Queued messages"))
        self._queue_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._queue_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._queue_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self._queue_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        layout.addWidget(self._queue_list)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        controls.setContentsMargins(0, 8, 0, 0)

        self.pause_btn = QPushButton(tr("Пауза", "Pause"))
        self.pause_btn.setObjectName("control-btn")
        self.pause_btn.clicked.connect(self._toggle_pause)

        self.skip_btn = _SkipButton(tr("Пропустить", "Skip"), lambda: self._inflight_id)
        self.skip_btn.setObjectName("control-btn")
        self.skip_btn.clicked.connect(self._skip_message)

        self.clear_btn = QPushButton(tr("Очистить", "Clear"))
        self.clear_btn.setObjectName("control-btn")
        self.clear_btn.clicked.connect(self._clear_queue)

        self.pause_btn.setToolTip(
            tr("Приостановить очередь после текущей реплики", "Pause after the current message")
        )
        self.skip_btn.setToolTip(
            tr(
                "Прервать текущее сообщение и перейти к следующему",
                "Interrupt the current message and go on to the next one",
            )
        )
        self.clear_btn.setToolTip(
            tr(
                "Убрать все ожидающие сообщения; текущая реплика не прерывается",
                "Remove all waiting messages; the current one goes on",
            )
        )
        controls.addWidget(self.pause_btn)
        controls.addWidget(self.skip_btn)
        controls.addWidget(self.clear_btn)
        layout.addLayout(controls)

        vol_layout = QHBoxLayout()
        vol_layout.setSpacing(10)
        vol_layout.setContentsMargins(0, 12, 0, 0)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setObjectName("volume-slider")
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(100)
        self.volume_slider.valueChanged.connect(self._set_volume)

        self._volume_value = QLabel("100%")
        vol_layout.addWidget(caption(tr("Общая громкость", "Master volume"), self.volume_slider))
        vol_layout.addWidget(self.volume_slider, 1)
        vol_layout.addWidget(self._volume_value)
        layout.addLayout(vol_layout)

    def add_message(self, message: PendingMessage) -> None:
        """Add a message to the queue with card widget."""
        self._messages.append(message)
        self._render_queue()
        self._update_status()
        self._update_controls()

    def _render_queue(self):
        """Show the current messages, reusing the cards that are already in the list."""
        if not self._messages:
            self._show_placeholder()
            return
        scroll = self._queue_list.verticalScrollBar()
        at_end, old = scroll.value() == scroll.maximum(), scroll.value()
        self._sync_cards()
        self._update_row_heights()
        if at_end:
            self._queue_list.scrollToBottom()
        else:
            scroll.setValue(old)

    def _show_placeholder(self) -> None:
        self._queue_list.clear()
        empty = QLabel(
            tr(
                "Здесь появятся сообщения из подключённого чата",
                "Messages of the connected chat appear here",
            )
        )
        empty.setWordWrap(True)
        empty.setProperty("role", "muted")
        empty.setContentsMargins(8, 4, 8, 4)
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        item = QListWidgetItem()
        item.setSizeHint(QSize(0, self._empty_height(empty)))
        self._queue_list.addItem(item)
        self._queue_list.setItemWidget(item, empty)

    def _sync_cards(self) -> None:
        """Turn the rows into the cards of the current messages with few changes."""
        keys = [_card_key(message) for message in self._messages]
        ahead = Counter(keys)
        for row, key in enumerate(keys):
            while (shown := self._row_key(row)) is not None and not ahead[shown]:
                self._remove_row(row)
            if shown != key:
                self._insert_card(row)
            card = self._queue_list.itemWidget(self._queue_list.item(row))
            if isinstance(card, QueueCard):
                card.set_current(row == self._current_index)
            ahead[key] -= 1
        while self._queue_list.count() > len(keys):
            self._remove_row(len(keys))

    def _row_key(self, row: int) -> tuple[str, ...] | None:
        """Return the key of a card, () for the placeholder, None past the end."""
        if row >= self._queue_list.count():
            return None
        card = self._queue_list.itemWidget(self._queue_list.item(row))
        return card.key if isinstance(card, QueueCard) else ()

    def _insert_card(self, row: int) -> None:
        card = QueueCard(self._messages[row])
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.AccessibleTextRole, card.accessibleName())
        self._queue_list.insertItem(row, item)
        self._queue_list.setItemWidget(item, card)

    def _remove_row(self, row: int) -> None:
        self._queue_list.removeItemWidget(self._queue_list.item(row))
        self._queue_list.takeItem(row)

    def _update_row_heights(self) -> None:
        width = self._queue_list.viewport().width()
        for row in range(self._queue_list.count()):
            item = self._queue_list.item(row)
            card = self._queue_list.itemWidget(item)
            if isinstance(card, QueueCard):
                item.setSizeHint(QSize(0, card.row_height(width)))
            elif isinstance(card, QLabel):
                item.setSizeHint(QSize(0, self._empty_height(card)))

    def _empty_height(self, label):
        width = max(80, self._queue_list.viewport().width() - 4)
        return max(40, label.heightForWidth(width) + 6)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if not hasattr(self, "_queue_list"):
            return
        self._update_row_heights()
        # Qt lays the rows out again only when a height changes, not the width.
        self._queue_list.scheduleDelayedItemsLayout()

    def set_controls_enabled(self, enabled: bool) -> None:
        self._controls_allowed = bool(enabled)
        self._update_controls()

    def _waiting(self):
        return [
            m
            for m in self._messages
            if not self._inflight_id or getattr(m, "message_id", None) != self._inflight_id
        ]

    def _update_controls(self):
        running = bool(getattr(self._controller, "running", True))
        enabled = self._controls_allowed
        # Master gain also applies to previews before a session exists.
        self.volume_slider.setEnabled(True)
        self.pause_btn.setEnabled(enabled and running)
        active = enabled and running
        self.skip_btn.setEnabled(
            active and bool(self._inflight_id) and self._inflight_id != self._skip_requested_id
        )
        self.clear_btn.setEnabled(active and bool(self._waiting()))

    def reflect_master_volume(self, value: int) -> None:
        self._volume = max(0, min(value, 100)) / 100
        previous = self.volume_slider.blockSignals(True)
        try:
            self.volume_slider.setValue(round(self._volume * 100))
        finally:
            self.volume_slider.blockSignals(previous)
        self._volume_value.setText(f"{self.volume_slider.value()}%")

    def set_controller(self, controller: SimpleModeController) -> None:
        """Bind a SimpleModeController: the buttons act on the worker,
        the list shows its queue of pending messages.
        """
        self._controller = controller
        self.skip_btn.take_target()
        self._skip_requested_id = None
        self._controller_sig = None
        self._start_controller_sync()
        self._sync_from_controller()

    def _start_controller_sync(self):
        if self._controller_timer is None:
            self._controller_timer = QTimer(self)
            self._controller_timer.setInterval(500)
            self._controller_timer.timeout.connect(self._sync_from_controller)
        if not self._controller_timer.isActive():
            self._controller_timer.start()

    def _sync_from_controller(self):
        """Mirror the controller queue and pause state into the list."""
        if self._controller is None:
            return
        self._show_stats(self._controller.sound_delay_s, self._controller.drop_counts)
        pending = list(self._controller.pending_messages)
        paused = bool(self._controller.paused)
        active_id = getattr(self._controller, "active_message_id", None)
        inflight = getattr(self._controller, "inflight_message", None)
        self._inflight_id = getattr(inflight, "message_id", None) or active_id
        if self._skip_requested_id != self._inflight_id:
            self._skip_requested_id = None
        if (
            inflight is not None
            and self._inflight_id
            and not any(getattr(m, "message_id", None) == self._inflight_id for m in pending)
        ):
            pending.insert(0, inflight)
        volume = getattr(self._controller, "volume", self._volume)
        if isinstance(volume, (float, int)):
            self.reflect_master_volume(round(volume * 100))
        sig = (
            [(getattr(m, "message_id", ""), m.user, m.message) for m in pending],
            paused,
            active_id,
            self._inflight_id,
            bool(getattr(self._controller, "running", True)),
        )
        if sig == self._controller_sig:
            return
        self._controller_sig = sig
        self._messages = [*pending]
        self._current_index = next(
            (
                i
                for i, msg in enumerate(pending)
                if active_id and getattr(msg, "message_id", None) == active_id
            ),
            -1,
        )
        self._is_playing = paused
        self._render_queue()
        self._update_status()
        self._update_controls()

    def _show_stats(self, delay_s: float | None, drops: dict[str, int]) -> None:
        texts = [_delay_text(delay_s), _drops_text(drops, _SHOWN_REASONS)]
        self.stats.setText(" · ".join(text for text in texts if text))
        self.stats.setToolTip(tooltip(_drops_text(drops, len(drops))))
        self.stats.setVisible(bool(self.stats.text()))

    def _toggle_pause(self):
        if self._controller is not None:
            if self._controller.paused:
                self._controller.resume()
                self._is_playing = False
            else:
                self._controller.pause()
                self._is_playing = True
            self._update_status()
            return
        self._is_playing = not self._is_playing
        self._update_status()

    def _skip_message(self) -> None:
        target = self.skip_btn.take_target()
        if self._controller is not None:
            if (
                target
                and target != self._skip_requested_id
                and self._controls_allowed
                and self._controller.running
            ):
                if self._controller.skip(target):
                    self._skip_requested_id = target
                self._sync_from_controller()
                self._update_controls()
            return
        if self._messages:
            self._messages.pop(0)
            self._current_index = -1
            self._render_queue()
            self._update_status()

    def _clear_queue(self):
        if self._controller is not None:
            self._controller.clear()
            self._sync_from_controller()
            return
        self._messages.clear()
        self._current_index = -1
        self._render_queue()
        self._update_status()

    def _set_volume(self, value: int) -> None:
        self._volume = value / 100.0
        self._volume_value.setText(f"{value}%")
        if self._controller is not None:
            self._controller.set_volume(self._volume)

    def _update_status(self) -> None:
        self._update_controls()
        self.pause_btn.setText(
            tr("Продолжить", "Resume") if self._is_playing else tr("Пауза", "Pause")
        )
        self.status_label.setText(self._status_text())

    def _status_text(self) -> str:
        if not self._messages:
            text = tr("Очередь пуста", "The queue is empty")
            return f"{text} · {tr('Пауза', 'Paused')}" if self._is_playing else text
        if self._current_index < 0 and not self._inflight_id:
            text = (
                tr("Пауза ({0} в очереди)", "Paused ({0} queued)")
                if self._is_playing
                else tr("Ожидание ({0} в очереди)", "Waiting ({0} queued)")
            )
            return text.format(len(self._messages))
        text = (
            tr("Играет · ожидают: {0}", "Speaking · waiting: {0}")
            if self._current_index >= 0
            else tr("Синтез речи · ожидают: {0}", "Synthesis · waiting: {0}")
        ).format(len(self._waiting()))
        rest = tr("Пауза после реплики", "Pause after this message")
        return f"{text} · {rest}" if self._is_playing else text
