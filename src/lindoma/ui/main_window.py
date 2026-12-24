"""The primary desktop workspace and ownership of its auxiliary windows."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from lindoma.core.session_settings import DEFAULT_MASTER_VOLUME, load_session, save_session
from lindoma.ui.preview_controller import preview_controller
from lindoma.ui.queue_panel import QueuePanel
from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.simple_mode import SimpleModeWindow
from lindoma.ui.theme import current_palette, theme_manager
from lindoma.ui.voice_catalog import VoiceCatalogWindow, request_catalog_shutdown
from lindoma.ui.voice_picker import VoicePicker


class MainWindow(QMainWindow):
    """Desktop workspace: live queue plus shortcuts to voices and session setup."""

    def __init__(self, registry, *, settings_path=None):
        super().__init__()
        self._registry = registry
        self.setWindowTitle("Lindoma — Multi-Engine Chat TTS")
        self.resize(960, 720)
        self._catalog_window = None
        self._simple_window = None
        self._pending_voice = None
        self._waiting_for_children = False
        self._appearance_window = None
        self._status_color = ""
        theme_manager().load(settings_path)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._setup_ui()
        theme_manager().changed.connect(self._retint_status)

    def _open_settings(self):
        from lindoma.ui.appearance import AppearanceDialog

        if self._appearance_window is None:
            self._appearance_window = AppearanceDialog(self)
        self._present(self._appearance_window)

    def _retint_status(self):
        self.set_status(self.status_label.text(), self._status_color)

    def _setup_ui(self):
        from pathlib import Path

        from PyQt6.QtGui import QPixmap
        from PyQt6.QtWidgets import QFrame

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(16, 12, 16, 8)
        layout.setSpacing(12)

        masthead = QHBoxLayout()
        logo = QLabel()
        px = QPixmap(str(Path(__file__).resolve().parents[1] / "assets" / "lindoma.png"))
        if not px.isNull():
            logo.setPixmap(
                px.scaled(
                    44,
                    44,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            masthead.addWidget(logo)
        brand = QVBoxLayout()
        brand.setSpacing(0)
        title = QLabel("Lindoma")
        title.setProperty("role", "title")
        brand.addWidget(title)
        caption = QLabel("Озвучка чата")
        caption.setProperty("role", "muted")
        brand.addWidget(caption)
        masthead.addLayout(brand)
        masthead.addStretch(1)
        self.settings_button = QPushButton("Настройки")
        self.settings_button.setAccessibleName("Настройки оформления")
        self.settings_button.setObjectName("settings-button")
        self.settings_button.setToolTip("Настройки оформления: тема и цвет")
        self.settings_button.clicked.connect(self._open_settings)
        masthead.addWidget(self.settings_button)
        layout.addLayout(masthead)

        actions = QHBoxLayout()
        self.simple_button = QPushButton("Настроить озвучку")
        self.simple_button.setObjectName("simple-mode-button")
        self.simple_button.setProperty("role", "accent")
        self.simple_button.setToolTip("Канал, голос, устройство и запуск озвучки")
        self.simple_button.clicked.connect(self._open_simple_mode)
        self.catalog_button = QPushButton("Каталог голосов")
        self.catalog_button.setObjectName("catalog-button")
        self.catalog_button.setToolTip("Найти, прослушать или установить голос")
        self.catalog_button.clicked.connect(self._open_voice_catalog)
        actions.addWidget(self.simple_button)
        actions.addWidget(self.catalog_button)
        actions.addStretch()
        layout.addLayout(actions)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setObjectName("main-splitter")
        self.splitter.setHandleWidth(3)
        self.splitter.setChildrenCollapsible(False)

        def panel(name, heading, subtitle):
            frame = QFrame()
            frame.setObjectName(name)
            frame.setProperty("role", "card")
            col = QVBoxLayout(frame)
            col.setContentsMargins(12, 12, 12, 12)
            col.setSpacing(6)
            label = QLabel(heading)
            label.setProperty("role", "heading")
            col.addWidget(label)
            hint = QLabel(subtitle)
            hint.setWordWrap(True)
            hint.setProperty("role", "muted")
            col.addWidget(hint)
            self.splitter.addWidget(frame)
            return col, hint

        left, _ = panel("left-panel", "Библиотека голосов", "Выберите голос для озвучки.")
        self.voice_picker = VoicePicker(self._registry)
        if hasattr(self.voice_picker, "selectionChanged"):
            self.voice_picker.selectionChanged.connect(self._on_catalog_voice_selected)
        left.addWidget(self.voice_picker, 1)
        right, self._queue_hint = panel(
            "right-panel",
            "Очередь озвучки",
            "Чтобы управлять очередью, нажмите «Настроить озвучку».",
        )
        self.queue_panel = QueuePanel(self._registry)
        if hasattr(self.queue_panel, "set_controls_enabled"):
            self.queue_panel.set_controls_enabled(False)
            # Same initial master gain as SimpleMode and the preview channel.
            master = load_session().master_volume
            self.queue_panel.reflect_master_volume(master)
            preview_controller().set_gain(master / 100.0)
            self.queue_panel.volume_slider.valueChanged.connect(
                lambda value: preview_controller().set_gain(value / 100.0)
            )
        right.addWidget(self.queue_panel, 1)
        self.splitter.setSizes([420, 540])
        # A splitter in the root layout propagates the sum of both panel minima
        # to the window manager before resizeEvent can switch to vertical.
        # The viewport isolates that constraint and scrolls on short screens.
        self.workspace = QScrollArea()
        self.workspace.setObjectName("workspace-scroll")
        self.workspace.setAccessibleName("Рабочая область")
        self.workspace.setFrameShape(QFrame.Shape.NoFrame)
        self.workspace.setWidgetResizable(True)
        self.workspace.setWidget(self.splitter)
        layout.addWidget(self.workspace, 1)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self._status_dot = QLabel("●")
        self._status_dot.setStyleSheet(f"color: {current_palette().SUCCESS};")
        self.status_label = plain(QLabel("Готов к работе"))
        self.status_label.setAccessibleName("Состояние Lindoma")
        self.status_label.setMaximumWidth(300)
        self.status_bar.addPermanentWidget(self._status_dot)
        self.status_bar.addPermanentWidget(self.status_label)
        self.status_bar.showMessage("Чат не подключён")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "splitter"):
            panels_width = sum(
                self.splitter.widget(i).minimumSizeHint().width()
                for i in range(self.splitter.count())
            )
            # Keep some room for scrollbar/frame on non-overlay platforms.
            threshold = max(800, panels_width + self.splitter.handleWidth() + 52)
            orientation = (
                Qt.Orientation.Vertical if self.width() < threshold else Qt.Orientation.Horizontal
            )
            if self.splitter.orientation() != orientation:
                self.splitter.setOrientation(orientation)
                self.splitter.setSizes([1, 1])

    def add_chat_message(self, message):
        self.queue_panel.add_message(message)
        self.set_status(f"Новое сообщение от {message.user}")

    def _open_voice_catalog(self):
        if self._catalog_window is None:
            self._catalog_window = VoiceCatalogWindow(parent=self)
            self._catalog_window.voice_installed.connect(self._on_catalog_voice_installed)
            self._catalog_window.voice_selected.connect(self._on_catalog_voice_selected)
        self._present(self._catalog_window)

    @staticmethod
    def _present(window):
        if window.isMinimized():
            window.showNormal()
        else:
            window.show()
        window.raise_()
        window.activateWindow()

    def _open_simple_mode(self):
        if self._simple_window is None:
            master = (
                self.queue_panel.volume_slider.value()
                if hasattr(self.queue_panel, "volume_slider")
                else DEFAULT_MASTER_VOLUME
            )
            self._simple_window = SimpleModeWindow(parent=self)
            if hasattr(self._simple_window, "set_voice_registry"):
                self._simple_window.set_voice_registry(self._registry)
            if hasattr(self.queue_panel, "set_controller"):
                # The user can set a quiet preview level before opening
                # session settings; don't replace it with SimpleMode's default.
                self._simple_window.controller.set_volume(master / 100.0)
                self._simple_window.reflect_master_volume(master)
                self.queue_panel.set_controller(self._simple_window.controller)
                self.queue_panel.volume_slider.valueChanged.connect(
                    self._simple_window.reflect_master_volume
                )
                if hasattr(self._simple_window, "master_volume_changed"):
                    self._simple_window.master_volume_changed.connect(
                        self.queue_panel.reflect_master_volume
                    )
                self.queue_panel.set_controls_enabled(True)
                self._queue_hint.setText("Очередь текущей сессии из простого режима.")
            if hasattr(self._simple_window, "_bridge"):
                self._simple_window._bridge.status.connect(self._session_status)
        if self._pending_voice is not None:
            self._apply_selected_voice(self._pending_voice)
            self._pending_voice = None
        self._present(self._simple_window)

    def _session_status(self, text, kind):
        # Do not place unbounded chat text in the permanent status bar.
        labels = {
            "connecting": "Подключение к чату",
            "connected": "Чат подключён",
            "reconnecting": "Восстанавливаем соединение",
            "idle": "Ожидаем сообщения",
            "playing": "Идёт озвучка",
            "error": "Ошибка сессии",
            "stopped": "Сессия остановлена",
            "paused": "Пауза",
        }
        if kind in labels:
            self.set_status(labels[kind])
            self.status_bar.clearMessage()

    def _on_catalog_voice_installed(self, voice_id):
        if self._simple_window is not None:
            self._simple_window.refresh_voices()
        if hasattr(self.voice_picker, "refresh_voices"):
            self.voice_picker.refresh_voices()

    def _on_catalog_voice_selected(self, voice_id):
        if not voice_id:
            return
        if self._simple_window is None:
            self._pending_voice = voice_id
            self.status_bar.showMessage("Голос будет применён при открытии настроек озвучки", 4000)
        else:
            self._apply_selected_voice(voice_id)

    def _apply_selected_voice(self, voice_id):
        accepted = self._simple_window.select_voice(voice_id)
        self.status_bar.showMessage(
            "Голос выбран для озвучки"
            if accepted
            else "Голос не применён. Проверьте голос в настройках озвучки.",
            6500,
        )
        return bool(accepted)

    def set_status(self, message, color=""):
        self._status_color = color
        self.status_label.setText(message)
        self.status_label.setToolTip(tooltip(message))
        valid = QColor(color) if color else None
        self.status_label.setStyleSheet(
            f"color: {valid.name()};" if valid and valid.isValid() else ""
        )
        if valid and valid.isValid():
            tone = valid.name()
        elif "ошиб" in message.lower():
            tone = current_palette().ERROR
        elif "пауза" in message.lower() or "пуста" in message.lower():
            tone = current_palette().WARNING
        else:
            tone = current_palette().SUCCESS
        self._status_dot.setStyleSheet(f"color: {tone};")

    def _wait_to_close(self, event, status):
        """Keep the GUI event loop alive while owned workers finish cleanup."""
        event.ignore()
        self.status_bar.showMessage(status)
        if not self._waiting_for_children:
            self._waiting_for_children = True
            self._close_timer = QTimer(self)
            self._close_timer.setInterval(100)
            self._close_timer.timeout.connect(self._retry_close)
            self._close_timer.start()

    def closeEvent(self, event):
        # Wait asynchronously for the session and trusted staged downloads. The
        # window remains alive so QThread.finished can release each worker.
        if self._simple_window is not None and not self._simple_window.close():
            self._wait_to_close(event, "Завершение сессии…")
            return
        preview = preview_controller()
        preview.cancel()
        if preview.playing:
            self._wait_to_close(event, "Остановка звука…")
            return
        if not request_catalog_shutdown():
            self._wait_to_close(event, "Завершение загрузок…")
            return
        if self._catalog_window is not None:
            self._catalog_window.close()
        if self._appearance_window is not None:
            self._appearance_window.close()
        self.voice_picker.close()
        if hasattr(self.queue_panel, "volume_slider"):
            try:
                save_session(master_volume=self.queue_panel.volume_slider.value())
            except OSError:
                pass  # An unwritable profile must not keep the window open.
        if self._waiting_for_children:
            self._close_timer.stop()
            self._waiting_for_children = False
        super().closeEvent(event)

    def _retry_close(self):
        if getattr(self._simple_window, "_running", False):
            return
        self.close()
