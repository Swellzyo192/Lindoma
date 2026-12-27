"""QueuePanel — message queue UI with card-style items and smooth animations."""

from __future__ import annotations

from typing import TYPE_CHECKING
from collections.abc import Callable
from PyQt6.QtGui import QMouseEvent, QResizeEvent
from typing_extensions import override

if TYPE_CHECKING:
    from lindoma.core.runtime import PendingMessage, SimpleModeController
    from lindoma.voices.registry import VoiceRegistry

from collections import Counter

from lindoma.ui.i18n import tr

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QLabel, QSlider, QSizePolicy, QStackedLayout,
    QWidget as QtWidget,
)
from PyQt6.QtCore import QEvent, Qt, QSize, QTimer

from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.style_state import set_style_state



def _card_key(message: object) -> tuple[str, ...]:
    """Match only identical displayed data and identity, never just row index."""
    return tuple(str(getattr(message, name, "")) for name in
                 ("message_id", "platform", "user", "message", "is_subscriber", "is_vip", "is_mod", "group_count"))


class QueueCard(QtWidget):
    """A single queue item card with platform badge and status."""

    def __init__(self, message: PendingMessage, is_current: bool = False, parent: QWidget | None=None) -> None:
        super().__init__(parent)
        self._msg = message
        self.key = _card_key(message)
        self._is_current = is_current
        self.setObjectName("queueCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumHeight(56)
        self._setup_ui()
        self._apply_style()

    def _setup_ui(self) -> None:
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
        count = getattr(self._msg, "group_count", 1)
        grouped = f" ×{count}" if count > 1 else ""
        self.setAccessibleName(f"{self._msg.platform}, {self._msg.user}: {self._msg.message}{grouped}")

    def row_height(self, available: int) -> int:
        # Up to three lines on narrow panels; full literal message via tooltip.
        line = self._body.fontMetrics().lineSpacing()
        height = self._body.heightForWidth(max(60, available - 28))
        return max(56, self._status_icon.sizeHint().height() + 11 + min(line * 3, max(line, height)))

    def _apply_style(self) -> None:
        role = (tr('Подписчик', 'Subscriber') if self._msg.is_subscriber else "VIP" if self._msg.is_vip
                else tr('Модератор', 'Moderator') if self._msg.is_mod else "")
        status = tr("Озвучивается", "Playing") if self._is_current else role
        count = getattr(self._msg, "group_count", 1)
        if count > 1:
            status = f"{status} · ×{count}" if status else f"×{count}"
        self._status_icon.setText(status)
        set_style_state(self._status_icon, "role", "success" if self._is_current else "muted")
        set_style_state(self, "active", self._is_current)

    def set_current(self, current: bool) -> None:
        if self._is_current != current:
            self._is_current = current
            self._apply_style()



class _SkipButton(QPushButton):
    """Keep the message identity from initial activation, never release."""

    def __init__(self, text: str, target: Callable[[], str | None]) -> None:
        super().__init__(text)
        self._resolve: Callable[[], str | None] = target
        self._target: str | None = None
        self._mouse_held: bool = False
        _ = self.pressed.connect(self._capture)

    def _capture(self) -> None:
        if not self._mouse_held:
            self._target = self._resolve()

    def take_target(self) -> str | None:
        target, self._target = self._target, None
        return target

    @override
    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            # Qt can emit pressed again when the held mouse re-enters.
            self._target = self._resolve()
            self._mouse_held = True
        super().mousePressEvent(event)

    @override
    def mouseDoubleClickEvent(self, event: QMouseEvent | None) -> None:
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            _ = self.take_target()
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
                _ = self.take_target()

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
                _ = self.take_target()
        return super().event(event)


class QueuePanel(QWidget):
    """Message queue display with playback controls."""

    def __init__(self, registry: VoiceRegistry, controller: SimpleModeController | None=None) -> None:
        super().__init__()
        self._registry = registry
        self._messages: list[PendingMessage] = []
        self._is_playing = False
        self._current_index = -1
        self._chat_state = 'disconnected'
        self._volume = 1.0
        # SimpleModeController (slice 1): when bound, pause/resume/skip
        # act on the real worker, and the list mirrors its queue.
        self._controller = controller
        self._controls_allowed = True
        self._inflight_id = None
        self._skip_requested_id = None
        self._controller_timer = None
        self._controller_sig = None
        self._setup_ui()
        self._render_queue()
        self._update_controls()
        if controller is not None:
            self.set_controller(controller)

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        
        self.status_label = plain(QLabel(tr('Очередь пуста', 'Queue empty')))
        self.status_label.setProperty("role", "muted")
        header.addWidget(self.status_label)
        header.addStretch()
        layout.addLayout(header)
        self.telemetry = plain(QLabel())
        self.telemetry.setWordWrap(True)
        self.telemetry.setProperty("role", "muted")
        self.telemetry.hide()
        layout.addWidget(self.telemetry)
        self.drops = plain(QLabel())
        self.drops.setObjectName("queueDropSummary")
        self.drops.setWordWrap(True)
        self.drops.setProperty("role", "muted")
        self.drops.hide()
        layout.addWidget(self.drops)

        self._queue_list = QListWidget(self)
        self._queue_list.setObjectName("queue-list")
        self._queue_list.setAccessibleName(tr('Сообщения в очереди', 'Queued messages'))
        self._queue_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._queue_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._queue_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        # A hint is not a message: no fake row, selection rectangle, tab stop
        # or screen-reader item when there are zero messages.
        self._empty_hint = plain(QLabel())
        self._empty_hint.setObjectName("queueEmptyHint")
        self._empty_hint.setProperty("role", "muted")
        self._empty_hint.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._empty_hint.setWordWrap(True)
        self._empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_hint.setContentsMargins(8, 8, 8, 8)
        self._queue_stack = QStackedLayout()
        self._queue_stack.addWidget(self._empty_hint)
        self._queue_stack.addWidget(self._queue_list)
        layout.addLayout(self._queue_stack, 1)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        controls.setContentsMargins(0, 8, 0, 0)
        
        self.pause_btn = QPushButton(tr('Пауза', 'Pause'))
        self.pause_btn.setObjectName("control-btn")
        self.pause_btn.clicked.connect(self._toggle_pause)
        
        self.skip_btn = _SkipButton(tr('Пропустить', 'Skip'), self._displayed_playing_id)
        self.skip_btn.setObjectName("control-btn")
        self.skip_btn.clicked.connect(self._skip_message)
        
        self.clear_btn = QPushButton(tr('Очистить', 'Clear'))
        self.clear_btn.setObjectName("control-btn")
        self.clear_btn.clicked.connect(self._clear_queue)
        
        self.pause_btn.setToolTip(tr('Приостановить очередь после текущей реплики', 'Pause the queue after the current message'))
        self.skip_btn.setAccessibleName(tr('Пропустить текущую реплику', 'Skip the current utterance'))
        self.clear_btn.setToolTip(tr('Убрать все ожидающие сообщения; текущая реплика не прерывается', 'Remove all queued messages without interrupting playback'))
        controls.addWidget(self.pause_btn)
        controls.addWidget(self.skip_btn)
        controls.addWidget(self.clear_btn)
        layout.addLayout(controls)

        vol_layout = QHBoxLayout()
        vol_layout.setSpacing(10)
        vol_layout.setContentsMargins(0, 12, 0, 0)
        
        vol_label = QLabel(tr('Общая громкость:', 'Master volume:'))
        vol_label.setProperty("role", "muted")
        
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setObjectName("volume-slider")
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(100)
        self.volume_slider.valueChanged.connect(self._set_volume)
        
        self.volume_slider.setAccessibleName(tr('Общая громкость', 'Master volume'))
        vol_label.setBuddy(self.volume_slider)
        self._volume_value = QLabel("100%")
        vol_layout.addWidget(vol_label)
        vol_layout.addWidget(self.volume_slider, 1)
        vol_layout.addWidget(self._volume_value)
        layout.addLayout(vol_layout)

    def add_message(self, message: PendingMessage) -> None:
        """Add a message to the queue with card widget."""
        self._messages.append(message)
        self._render_queue()
        self._update_status()
        self._update_controls()

    def _render_queue(self) -> None:
        """Reuse matching cards under FIFO updates; only new rows allocate widgets."""
        scroll = self._queue_list.verticalScrollBar()
        at_end, old = scroll.value() == scroll.maximum(), scroll.value()
        if not self._messages:
            if self._queue_list.count():
                self._queue_list.clear()
            self._sync_empty_hint()
            self._queue_stack.setCurrentWidget(self._empty_hint)
            self.status_label.hide()
            return
        self.status_label.show()
        self._queue_stack.setCurrentWidget(self._queue_list)
        keys = [_card_key(msg) for msg in self._messages]
        ahead = Counter(keys)
        width = self._queue_list.viewport().width()
        for row, key in enumerate(keys):
            while (shown := self._row_key(row)) is not None and not ahead[shown]:
                self._remove_row(row)
            if shown != key:
                card = QueueCard(self._messages[row], is_current=(row == self._current_index))
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.AccessibleTextRole, card.accessibleName())
                self._queue_list.insertItem(row, item)
                self._queue_list.setItemWidget(item, card)
            item = self._queue_list.item(row)
            card = self._queue_list.itemWidget(item)
            if isinstance(card, QueueCard):
                card.set_current(row == self._current_index)
                size = QSize(0, card.row_height(width))
                if size != item.sizeHint():
                    item.setSizeHint(size)
            ahead[key] -= 1
        while self._queue_list.count() > len(keys):
            self._remove_row(len(keys))
        if at_end:
            self._queue_list.scrollToBottom()
        else:
            scroll.setValue(old)

    def _row_key(self, row: int) -> tuple[str, ...] | None:
        if row >= self._queue_list.count():
            return None
        card = self._queue_list.itemWidget(self._queue_list.item(row))
        return card.key if isinstance(card, QueueCard) else ()

    def _remove_row(self, row: int) -> None:
        item = self._queue_list.item(row)
        self._queue_list.removeItemWidget(item)
        self._queue_list.takeItem(row)

    def _sync_empty_hint(self) -> None:
        # "running" also covers authentication and reconnect; only a listener's
        # connected event is evidence that we are really waiting for chat.
        if self._chat_state == "reconnecting":
            hint = tr("Ждём восстановления связи с чатом.", "Waiting to reconnect to chat.")
        elif self._chat_state == "connecting":
            hint = tr("Открываем чат…", "Opening chat…")
        elif self._chat_state == "terminal_error":
            hint = tr("Устраните причину остановки и нажмите «Старт».",
                      "Resolve the issue, then select Start.")
        elif self._is_playing:  # The controller is paused, not playing.
            hint = tr("Озвучка на паузе. Нажмите «Продолжить».",
                      "Speech is paused. Select Resume to continue.")
        elif self._chat_state == "connected":
            hint = tr("Пока тихо. Ждём сообщений.", "All caught up. Waiting for a message.")
        else:
            hint = tr("Подключите чат для озвучки.", "Connect a chat to read it aloud.")
        self._empty_hint.setText(hint)

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        if not hasattr(self, "_queue_list"):
            return
        width = self._queue_list.viewport().width()
        for i in range(self._queue_list.count()):
            item = self._queue_list.item(i)
            card = self._queue_list.itemWidget(item)
            if isinstance(card, QueueCard):
                item.setSizeHint(QSize(0, card.row_height(width)))
        # An unchanged height does not make Qt resize the embedded widget.
        self._queue_list.scheduleDelayedItemsLayout()


    def set_controls_enabled(self, enabled: bool) -> None:
        self._controls_allowed = bool(enabled)
        self._update_controls()

    def _waiting(self) -> list[PendingMessage]:
        return [m for m in self._messages if not self._inflight_id
                or getattr(m, "message_id", None) != self._inflight_id]

    def _update_controls(self) -> None:
        running = bool(getattr(self._controller, "running", True))
        enabled = self._controls_allowed
        # Master gain is also used for previews before a session exists.
        self.volume_slider.setEnabled(True)
        self.pause_btn.setEnabled(enabled and running)
        pause_hint = (tr("Продолжить озвучку очереди.", "Resume reading the queue.")
                      if self._is_playing else
                      tr("Приостановить очередь после текущей реплики.", "Pause after the current message."))
        self.pause_btn.setToolTip(pause_hint)
        self.pause_btn.setAccessibleDescription(pause_hint)
        removable = enabled and running and bool(self._waiting())
        playing = self._displayed_playing_id()
        can_skip = (enabled and running and bool(playing)
                    and playing != self._skip_requested_id
                    and callable(getattr(self._controller, "skip_current", None)))
        self.skip_btn.setEnabled(can_skip)
        if self._skip_requested_id and self._skip_requested_id == self._inflight_id:
            hint = tr("Прерывается текущая реплика. Следующие сообщения сохранены.",
                      "Stopping the current utterance. Queued messages are kept.")
        elif can_skip:
            hint = tr("Прервать только текущую озвучку. Следующие сообщения останутся в очереди.",
                      "Interrupt only the current utterance. Queued messages are kept.")
        else:
            hint = tr("Доступно во время озвучки. Ожидающие сообщения не удаляются.",
                      "Available during playback. Queued messages are not removed.")
        self.skip_btn.setToolTip(hint)
        self.skip_btn.setAccessibleDescription(hint)
        self.clear_btn.setEnabled(removable)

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
        the list shows its queue of pending messages."""
        self._controller = controller
        self._controller_sig = None
        _ = self.skip_btn.take_target()
        self._skip_requested_id = None
        self._start_controller_sync()
        self._sync_from_controller()

    def _start_controller_sync(self) -> None:
        if self._controller_timer is None:
            self._controller_timer = QTimer(self)
            self._controller_timer.setInterval(500)
            self._controller_timer.timeout.connect(self._sync_from_controller)
        if not self._controller_timer.isActive():
            self._controller_timer.start()

    def _sync_drops(self, counts: object) -> None:
        # Never show raw diagnostic/category strings or transcript text here.
        labels = {
            "queue_full": ("переполнена очередь", "queue full"),
            "stale": ("устарели", "expired"),
            "cooldown": ("повтор от зрителя", "viewer cooldown"),
            "blocked_preset": ("словарь платформы", "platform word list"),
            "blocked_word": ("фильтр слов", "word filter"),
            "focus_filtered": ("фокус: без обращения", "focus: not addressed"),
            "replacement_invalid": ("недопустимая замена", "invalid replacement"),
            "link": ("ссылки", "links"),
            "no_alphanumeric": ("без букв и цифр", "no letters or digits"),
            "filter": ("фильтр", "filter"),
            "empty": ("пустые", "empty"),
            "input_too_long": ("слишком длинное сообщение", "oversized message"),
            "unsupported_text": ("движок не поддерживает текст", "unsupported text"),
            "synthesis_failed": ("ошибка синтеза", "synthesis error"),
            "processing_failed": ("ошибка обработки", "processing error"),
            "playback_failed": ("ошибка вывода звука", "audio output error"),
            "skipped": ("пропущены вручную", "manually skipped"),
            "cleared": ("очищена очередь", "queue cleared"),
            "stopped": ("остановлена сессия", "session stopped"),
        }
        grouped = 0
        groups = {}
        for code, count in counts.items() if isinstance(counts, dict) else ():
            if type(count) is int and count > 0:
                if code == "duplicate_grouped":
                    grouped = count
                    continue
                label = tr(*labels.get(code, ("прочие", "other")))
                groups[label] = groups.get(label, 0) + count
        if not groups and not grouped:
            self.drops.clear()
            self.drops.hide()
            return
        summary = tr("Пропущено или прервано после получения: {0}", "Skipped or interrupted after receipt: {0}").format(sum(groups.values()))
        reasons = [f"{name}: {n}" for name, n in sorted(groups.items(), key=lambda pair: -pair[1])]
        headline = [summary] if groups else []
        if grouped:
            headline.append(tr("Объединено повторов: {0}", "Grouped repeats: {0}").format(grouped))
        visible = " · ".join([*headline, *reasons[:2]])
        if len(reasons) > 2:
            visible += tr(" · ещё: {0}", " · more: {0}").format(len(reasons) - 2)
        self.drops.setText(visible)
        self.drops.setToolTip("\n".join([*headline, *reasons]))
        self.drops.setAccessibleDescription(self.drops.toolTip())
        self.drops.show()

    def sync_playback_state(self, _text: str, kind: str) -> None:
        # The periodic poll alone can miss short utterances. Follow playback
        # transitions, reading current state rather than a delayed signal's text.
        if kind in {"connecting", "connected", "reconnecting", "stopped", "terminal_error"}:
            self._chat_state = kind
            if not self._messages:
                self._sync_empty_hint()
        if kind in ("playing", "idle", "paused", "stopped", "terminal_error"):
            self._sync_from_controller()

    def _sync_from_controller(self) -> None:
        """Mirror the controller queue and pause state into the list."""
        if self._controller is None:
            return
        c = self._controller
        self._sync_drops(getattr(c, "drop_counts", {}))
        from lindoma.core.runtime import SimpleModeController
        if isinstance(c, SimpleModeController):
            engine = c._engines.get(c._engine_name if c.running else "silero")
            device = getattr(engine, "active_compute_device", None)
            parts = []
            if c.running:
                parts.append(c._engine_name.capitalize())
            elif c.warming or getattr(engine, "has_warm_worker", False) is True:
                parts.append("Silero")
            if parts and isinstance(device, str):
                parts.append(device.upper())
            if c.warming:
                parts.append(tr("Готовим голос…", "Preparing voice…"))
            elif parts and not c.running:
                parts.append(tr("Готов", "Ready"))
            if c.running:
                if c.rendering:
                    parts.append(tr("Синтез…", "Rendering…"))
                parts.append(tr("В буфере {0}", "Buffered {0}").format(c.ready_count))
                if c.last_synth_ms is not None:
                    parts.append(tr("Синтез {0} мс", "Synthesis {0} ms").format(c.last_synth_ms))
                if c.last_latency_ms is not None:
                    parts.append(tr("До звука {0} мс", "To audio {0} ms").format(c.last_latency_ms))
            self.telemetry.setText(" · ".join(parts))
            self.telemetry.setVisible(bool(parts))
        pending = list(self._controller.pending_messages)
        paused = bool(self._controller.paused)
        active_id = getattr(self._controller, "active_message_id", None)
        inflight = getattr(self._controller, "inflight_message", None)
        self._inflight_id = getattr(inflight, "message_id", None) or active_id
        if self._skip_requested_id != self._inflight_id:
            self._skip_requested_id = None
        if inflight is not None and self._inflight_id and not any(
                getattr(m, "message_id", None) == self._inflight_id for m in pending):
            pending.insert(0, inflight)
        volume = getattr(self._controller, "volume", self._volume)
        if isinstance(volume, (float, int)):
            self.reflect_master_volume(round(volume * 100))
        sig = ([_card_key(m) for m in pending],
               paused, active_id, self._inflight_id, bool(getattr(self._controller, "running", True)))
        if sig == self._controller_sig:
            return
        self._controller_sig = sig
        self._messages = pending
        self._current_index = next((i for i, msg in enumerate(pending)
                                    if active_id and getattr(msg, 'message_id', None) == active_id), -1)
        self._is_playing = paused
        self.pause_btn.setText(tr('Продолжить', 'Resume') if paused else tr('Пауза', 'Pause'))
        self._render_queue()
        self._update_status()
        self._update_controls()

    def _toggle_pause(self) -> None:
        if self._controller is not None:
            if self._controller.paused:
                self._controller.resume()
                self._is_playing = False
                self.pause_btn.setText(tr('Пауза', 'Pause'))
            else:
                self._controller.pause()
                self._is_playing = True
                self.pause_btn.setText(tr('Продолжить', 'Resume'))
            self._update_status()
            return
        self._is_playing = not self._is_playing
        self.pause_btn.setText(tr('Продолжить', 'Resume') if self._is_playing else tr('Пауза', 'Pause'))
        self._update_status()

    def _displayed_playing_id(self) -> str | None:
        if 0 <= self._current_index < len(self._messages):
            return getattr(self._messages[self._current_index], "message_id", None)
        return None

    def _skip_message(self) -> None:
        target = self.skip_btn.take_target()
        skip = getattr(self._controller, "skip_current", None)
        if (not self._controls_allowed or not target or target == self._skip_requested_id
                or not callable(skip)):
            return
        if skip(target):
            self._skip_requested_id = target
            self._update_status()
        self._sync_from_controller()

    def _clear_queue(self) -> None:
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
        if not self._messages:
            self._sync_empty_hint()
            self.status_label.setText(tr('Очередь пуста · Пауза', 'Queue empty · Paused') if self._is_playing else tr('Очередь пуста', 'Queue empty'))
        elif self._skip_requested_id and self._skip_requested_id == self._inflight_id:
            self.status_label.setText(tr('Прерываю текущую реплику · ожидают: {0}',
                                         'Stopping current utterance · waiting: {0}').format(len(self._waiting())))
        elif self._current_index >= 0:
            rest = tr(' · Пауза после реплики', ' · Pause after message') if self._is_playing else ""
            self.status_label.setText(tr('Играет · ожидают: {v0}{v1}', 'Playing · waiting: {v0}{v1}').format(v0=len(self._waiting()), v1=rest))
        elif self._inflight_id:
            rest = tr(' · Пауза после реплики', ' · Pause after message') if self._is_playing else ""
            self.status_label.setText(tr('Синтез речи · ожидают: {v0}{v1}', 'Synthesizing speech · waiting: {v0}{v1}').format(v0=len(self._waiting()), v1=rest))
        elif self._is_playing:
            self.status_label.setText(tr('Пауза ({v0} в очереди)', 'Paused ({v0} queued)').format(v0=len(self._messages)))
        else:
            self.status_label.setText(tr('Ожидание ({v0} в очереди)', 'Waiting ({v0} queued)').format(v0=len(self._messages)))
