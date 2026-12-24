"""QueuePanel — message queue UI with card-style items and smooth animations."""

from __future__ import annotations

from collections import Counter

from PyQt6.QtCore import QSize, Qt, QTimer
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

from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.style_state import set_style_state

# ============================================
# Queue Item Card
# ============================================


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
        # Up to three lines on narrow panels; full literal message via tooltip.
        line = self._body.fontMetrics().lineSpacing()
        height = self._body.heightForWidth(max(60, available - 28))
        return max(
            56, self._status_icon.sizeHint().height() + 11 + min(line * 3, max(line, height))
        )

    def _apply_style(self):
        role = (
            "Подписчик"
            if self._msg.is_subscriber
            else "VIP"
            if self._msg.is_vip
            else "Модератор"
            if self._msg.is_mod
            else ""
        )
        self._status_icon.setText("Озвучивается" if self._is_current else role)
        set_style_state(self._status_icon, "role", "success" if self._is_current else "muted")
        set_style_state(self, "active", self._is_current)

    def set_current(self, current: bool):
        self._is_current = current
        self._apply_style()


# ============================================
# QueuePanel Widget
# ============================================


class QueuePanel(QWidget):
    """Message queue display with playback controls."""

    def __init__(self, registry, controller=None):
        super().__init__()
        self._registry = registry
        self._messages: list[object] = []
        self._is_playing = False
        self._current_index = -1
        self._volume = 1.0
        # SimpleModeController (slice 1): when bound, pause/resume/skip
        # act on the real worker, and the list mirrors its queue.
        self._controller = controller
        self._controls_allowed = True
        self._inflight_id = None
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

        # Header
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)

        self.status_label = plain(QLabel("Очередь пуста"))
        self.status_label.setProperty("role", "muted")
        header.addWidget(self.status_label)
        header.addStretch()
        layout.addLayout(header)

        # Queue list
        self._queue_list = QListWidget(self)
        self._queue_list.setObjectName("queue-list")
        self._queue_list.setAccessibleName("Сообщения в очереди")
        self._queue_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._queue_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._queue_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        layout.addWidget(self._queue_list)

        # Controls row
        controls = QHBoxLayout()
        controls.setSpacing(8)
        controls.setContentsMargins(0, 8, 0, 0)

        self.pause_btn = QPushButton("Пауза")
        self.pause_btn.setObjectName("control-btn")
        self.pause_btn.clicked.connect(self._toggle_pause)

        self.skip_btn = QPushButton("Пропустить")
        self.skip_btn.setObjectName("control-btn")
        self.skip_btn.clicked.connect(self._skip_message)

        self.clear_btn = QPushButton("Очистить")
        self.clear_btn.setObjectName("control-btn")
        self.clear_btn.clicked.connect(self._clear_queue)

        self.pause_btn.setToolTip("Приостановить очередь после текущей реплики")
        self.skip_btn.setToolTip(
            "Убрать следующее ожидающее сообщение; текущая реплика не прерывается"
        )
        self.clear_btn.setToolTip("Убрать все ожидающие сообщения; текущая реплика не прерывается")
        controls.addWidget(self.pause_btn)
        controls.addWidget(self.skip_btn)
        controls.addWidget(self.clear_btn)
        layout.addLayout(controls)

        # Volume slider
        vol_layout = QHBoxLayout()
        vol_layout.setSpacing(10)
        vol_layout.setContentsMargins(0, 12, 0, 0)

        vol_label = QLabel("Громкость:")
        vol_label.setProperty("role", "muted")

        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setObjectName("volume-slider")
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(100)
        self.volume_slider.valueChanged.connect(self._set_volume)

        self.volume_slider.setAccessibleName("Общая громкость")
        vol_label.setBuddy(self.volume_slider)
        self._volume_value = QLabel("100%")
        vol_layout.addWidget(vol_label)
        vol_layout.addWidget(self.volume_slider, 1)
        vol_layout.addWidget(self._volume_value)
        layout.addLayout(vol_layout)

    def add_message(self, message):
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
        empty = QLabel("Здесь появятся сообщения из подключённого чата")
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
            # Rows that no remaining message needs, including the placeholder.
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

    # -- Controller binding (slice 1) ----------------------------------------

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
        # Master gain is also used for previews before a session exists.
        self.volume_slider.setEnabled(True)
        self.pause_btn.setEnabled(enabled and running)
        removable = enabled and running and bool(self._waiting())
        self.skip_btn.setEnabled(removable)
        self.clear_btn.setEnabled(removable)

    def reflect_master_volume(self, value):
        self._volume = max(0, min(value, 100)) / 100
        previous = self.volume_slider.blockSignals(True)
        try:
            self.volume_slider.setValue(round(self._volume * 100))
        finally:
            self.volume_slider.blockSignals(previous)
        self._volume_value.setText(f"{self.volume_slider.value()}%")

    def set_controller(self, controller):
        """Bind a SimpleModeController: the buttons act on the worker,
        the list shows its queue of pending messages.
        """
        self._controller = controller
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
        pending = list(self._controller.pending_messages)
        paused = bool(self._controller.paused)
        active_id = getattr(self._controller, "active_message_id", None)
        inflight = getattr(self._controller, "inflight_message", None)
        self._inflight_id = getattr(inflight, "message_id", None) or active_id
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
        self._messages = pending
        self._current_index = next(
            (
                i
                for i, msg in enumerate(pending)
                if active_id and getattr(msg, "message_id", None) == active_id
            ),
            -1,
        )
        self._is_playing = paused
        self.pause_btn.setText("Продолжить" if paused else "Пауза")
        self._render_queue()
        self._update_status()
        self._update_controls()

    def _toggle_pause(self):
        if self._controller is not None:
            if self._controller.paused:
                self._controller.resume()
                self._is_playing = False
                self.pause_btn.setText("Пауза")
            else:
                self._controller.pause()
                self._is_playing = True
                self.pause_btn.setText("Продолжить")
            self._update_status()
            return
        self._is_playing = not self._is_playing
        self.pause_btn.setText("Продолжить" if self._is_playing else "Пауза")
        self._update_status()

    def _skip_message(self):
        if self._controller is not None:
            # Skip drops the next message in the worker queue, leaving the current one alone.
            waiting = self._waiting()
            if not waiting:
                return
            skip_waiting = getattr(self._controller, "skip_waiting", None)
            if callable(skip_waiting):
                skip_waiting(getattr(waiting[0], "message_id", None))
            else:
                self._controller.skip()
            self._sync_from_controller()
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

    def _set_volume(self, value):
        self._volume = value / 100.0
        self._volume_value.setText(f"{value}%")
        if self._controller is not None:
            self._controller.set_volume(self._volume)

    def _update_status(self):
        self._update_controls()
        if not self._messages:
            self.status_label.setText(
                "Очередь пуста · Пауза" if self._is_playing else "Очередь пуста"
            )
        elif self._current_index >= 0:
            rest = " · Пауза после реплики" if self._is_playing else ""
            self.status_label.setText(f"Играет · ожидают: {len(self._waiting())}{rest}")
        elif self._inflight_id:
            rest = " · Пауза после реплики" if self._is_playing else ""
            self.status_label.setText(f"Синтез речи · ожидают: {len(self._waiting())}{rest}")
        elif self._is_playing:
            self.status_label.setText(f"Пауза ({len(self._messages)} в очереди)")
        else:
            self.status_label.setText(f"Ожидание ({len(self._messages)} в очереди)")
