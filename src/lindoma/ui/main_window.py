"""The main window: one tab per page, and the settings dialog."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from typing_extensions import override

from lindoma.core.session_settings import load_session, save_session
from lindoma.ui import i18n
from lindoma.ui.cards import Card, name_widget
from lindoma.ui.i18n import tr
from lindoma.ui.lazy_page import LazyPage
from lindoma.ui.preview_controller import preview_controller
from lindoma.ui.queue_panel import QueuePanel
from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.theme import current_palette, theme_manager
from lindoma.ui.window_geometry import fit_initial

# The pages are imported when they are built: they bring in the speech runtime, the voice
# index and the catalog, which would double the time to the first window.
if TYPE_CHECKING:
    from collections.abc import Callable

    from PyQt6.QtGui import QCloseEvent, QResizeEvent, QShowEvent

    from lindoma.core.runtime import PendingMessage
    from lindoma.ui.history_page import HistoryPage
    from lindoma.ui.phrase_page import PhrasePage
    from lindoma.ui.settings_dialog import SettingsDialog
    from lindoma.ui.simple_mode import SimpleModeWindow
    from lindoma.ui.voice_catalog import VoiceCatalogWindow
    from lindoma.ui.voice_picker import VoicePicker
    from lindoma.voices.registry import VoiceRegistry

_LOGO_SIZE = 44
# Below this width the session and the queue stand one above the other.
_SIDE_BY_SIDE_WIDTH = 800
_SCROLL_BAR_ROOM = 52


class MainWindow(QMainWindow):
    """Owns the session, the queue panel and the pages around them."""

    def __init__(self, registry: VoiceRegistry, *, settings_path: Path | None = None) -> None:
        super().__init__()
        self._registry = registry
        self._catalog_window: VoiceCatalogWindow | None = None
        self._simple_window: SimpleModeWindow | None = None
        self._settings_window: SettingsDialog | None = None
        self.voice_picker: VoicePicker | None = None
        self._phrase_page: PhrasePage | None = None
        self._pending_voice = ""
        self._status_color = ""
        i18n.configure(settings_path)
        theme_manager().load(settings_path)
        self.setWindowTitle("Lindoma — Multi-Engine Chat TTS")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._close_timer = QTimer(self)
        self._close_timer.setInterval(100)
        self._close_timer.timeout.connect(self._retry_close)
        self._setup_ui()
        fit_initial(self, 960, 720)
        theme_manager().changed.connect(self._retint_status)
        if os.environ.get("LINDOMA_EDGE_CATALOG_REFRESH", "1") != "0":
            self._edge_refresh_done = registry.start_edge_refresh()
            self._edge_timer = QTimer(self)
            self._edge_timer.timeout.connect(self._apply_edge_refresh)
            self._edge_timer.start(150)

    # -- layout --------------------------------------------------------------

    def _setup_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(16, 12, 16, 8)
        layout.setSpacing(12)
        layout.addLayout(self._masthead())
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self._stream_page(), tr("Стрим", "Stream"))
        self.test_page = self._add_page(tr("Тест-чат", "Test chat"), self._build_test_chat)
        self.history_page = self._add_page(tr("История", "History"), self._build_history)
        self.library_page = self._add_page(tr("Библиотека", "Library"), self._build_library)
        self.catalog_page = self._add_page(tr("Каталог", "Catalog"), self._build_catalog)
        layout.addWidget(self.tabs, 1)
        self._setup_status_bar()

    def _add_page(self, title: str, build: Callable[[], QWidget]) -> LazyPage:
        page = LazyPage(build)
        self.tabs.addTab(page, title)
        return page

    def _masthead(self) -> QHBoxLayout:
        row = QHBoxLayout()
        image = QPixmap(str(Path(__file__).resolve().parents[1] / "assets" / "lindoma.png"))
        if not image.isNull():
            logo = QLabel()
            logo.setPixmap(
                image.scaled(
                    _LOGO_SIZE,
                    _LOGO_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            row.addWidget(logo)
        brand = QVBoxLayout()
        brand.setSpacing(0)
        for text, role in (("Lindoma", "title"), (tr("Озвучка чата", "Chat speech"), "muted")):
            line = QLabel(text)
            line.setProperty("role", role)
            brand.addWidget(line)
        row.addLayout(brand)
        row.addStretch(1)
        self.settings_button = QPushButton(tr("Настройки", "Settings"))
        name_widget(self.settings_button, "settings-button")
        self.settings_button.clicked.connect(self._open_settings)
        row.addWidget(self.settings_button)
        return row

    def _stream_page(self) -> QWidget:
        self._session_panel = QWidget()
        QVBoxLayout(self._session_panel).setContentsMargins(0, 0, 0, 0)
        queue = Card(tr("Очередь озвучки", "Speech queue"))
        self.queue_panel = QueuePanel(self._registry)
        self.queue_panel.set_controls_enabled(False)
        master = load_session().master_volume
        self.queue_panel.reflect_master_volume(master)
        preview_controller().set_gain(master / 100)
        self.queue_panel.volume_slider.valueChanged.connect(self._set_preview_gain)
        queue.body.addWidget(self.queue_panel, 1)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        name_widget(self.splitter, "main-splitter")
        self.splitter.setHandleWidth(3)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self._session_panel)
        self.splitter.addWidget(queue)
        self._share_space()
        # The viewport keeps the minimum widths of both panels from limiting the window,
        # which could then never become narrow enough to stack them.
        self.workspace = QScrollArea()
        name_widget(self.workspace, "workspace-scroll")
        self.workspace.setFrameShape(QFrame.Shape.NoFrame)
        self.workspace.setWidgetResizable(True)
        self.workspace.setWidget(self.splitter)
        return self.workspace

    @staticmethod
    def _set_preview_gain(value: int) -> None:
        preview_controller().set_gain(value / 100)

    def _setup_status_bar(self) -> None:
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self._status_dot = QLabel("●")
        self._status_dot.setStyleSheet(f"color: {current_palette().SUCCESS};")
        self.status_label = plain(QLabel(tr("Готов к работе", "Ready")))
        self.status_label.setAccessibleName(tr("Состояние Lindoma", "Lindoma status"))
        self.status_label.setMaximumWidth(300)
        self.status_bar.addPermanentWidget(self._status_dot)
        self.status_bar.addPermanentWidget(self.status_label)
        self.status_bar.showMessage(tr("Чат не подключён", "The chat is not connected"))

    def _reflow(self) -> None:
        panels = (self.splitter.widget(index) for index in range(self.splitter.count()))
        needed = sum(panel.minimumSizeHint().width() for panel in panels if panel is not None)
        side_by_side = self.width() >= max(_SIDE_BY_SIDE_WIDTH, needed + _SCROLL_BAR_ROOM)
        orientation = Qt.Orientation.Horizontal if side_by_side else Qt.Orientation.Vertical
        if self.splitter.orientation() != orientation:
            self.splitter.setOrientation(orientation)
            self._share_space()

    def _share_space(self) -> None:
        stacked = self.splitter.orientation() == Qt.Orientation.Vertical
        self.splitter.setSizes([600, 400] if stacked else [500, 500])

    @override
    def resizeEvent(self, a0: QResizeEvent | None) -> None:
        super().resizeEvent(a0)
        self._reflow()

    @override
    def showEvent(self, a0: QShowEvent | None) -> None:
        super().showEvent(a0)
        # The window appears first; the session follows in the next turn of the event loop.
        QTimer.singleShot(0, self._show_session)

    def _show_session(self) -> None:
        if self.isVisible():
            self._session()

    # -- pages ---------------------------------------------------------------

    def _session(self) -> SimpleModeWindow:
        if self._simple_window is None:
            self._simple_window = self._build_session()
            if self._pending_voice:
                self._apply_selected_voice(self._pending_voice)
                self._pending_voice = ""
        return self._simple_window

    def _build_session(self) -> SimpleModeWindow:
        from lindoma.ui.simple_mode import SimpleModeWindow

        # The slider may have moved before the session was ready.
        master = self.queue_panel.volume_slider.value()
        session = SimpleModeWindow(registry=self._registry, parent=self)
        session.embed()
        session.controller.set_volume(master / 100)
        session.reflect_master_volume(master)
        session.master_volume_changed.connect(self.queue_panel.reflect_master_volume)
        session.catalog_requested.connect(self._open_voice_catalog)
        session.status_changed.connect(self._session_status)
        self.queue_panel.volume_slider.valueChanged.connect(session.reflect_master_volume)
        self.queue_panel.set_controller(session.controller)
        self.queue_panel.set_controls_enabled(True)
        panel = self._session_panel.layout()
        if panel is not None:
            panel.addWidget(session)
        self._reflow()
        self._share_space()
        return session

    def _build_test_chat(self) -> PhrasePage:
        from lindoma.ui.phrase_page import PhrasePage

        self._phrase_page = PhrasePage(self._session())
        self._phrase_page.voice_button.clicked.connect(self._open_simple_mode)
        return self._phrase_page

    def _build_history(self) -> HistoryPage:
        from lindoma.ui.history_page import HistoryPage

        return HistoryPage(self._session().controller)

    def _build_library(self) -> VoicePicker:
        from lindoma.ui.voice_picker import VoicePicker

        self.voice_picker = VoicePicker(self._registry)
        self.voice_picker.voice_chosen.connect(self._on_catalog_voice_selected)
        return self.voice_picker

    def _build_catalog(self) -> VoiceCatalogWindow:
        from lindoma.ui.voice_catalog import VoiceCatalogWindow

        catalog = VoiceCatalogWindow(parent=self)
        catalog.setWindowFlags(Qt.WindowType.Widget)
        catalog.voice_installed.connect(self._on_catalog_voice_installed)
        catalog.voice_selected.connect(self._on_catalog_voice_selected)
        self._catalog_window = catalog
        return catalog

    def _open_simple_mode(self) -> None:
        self._session()
        self.tabs.setCurrentWidget(self.workspace)

    def _open_voice_catalog(self) -> None:
        self.catalog_page.ensure_built()
        self.tabs.setCurrentWidget(self.catalog_page)

    def _open_settings(self) -> None:
        from lindoma.ui.settings_dialog import SettingsDialog

        if self._settings_window is None:
            self._settings_window = SettingsDialog(self._session(), self._open_simple_mode, self)
        self._settings_window.show()
        self._settings_window.raise_()
        self._settings_window.activateWindow()

    # -- voices --------------------------------------------------------------

    def _apply_edge_refresh(self) -> None:
        if self._edge_refresh_done.is_set():
            self._edge_timer.stop()
            if self._registry.edge_catalog_refreshed and self._simple_window is not None:
                self._simple_window.refresh_voices()

    def _on_catalog_voice_installed(self, _voice_id: str) -> None:
        if self._simple_window is not None:
            self._simple_window.refresh_voices()
        if self.voice_picker is not None:
            self.voice_picker.refresh_voices()

    def _on_catalog_voice_selected(self, voice_id: str) -> None:
        if self._simple_window is None:
            self._pending_voice = voice_id
        else:
            self._apply_selected_voice(voice_id)

    def _apply_selected_voice(self, voice_id: str) -> None:
        accepted = self._session().select_voice(voice_id)
        self.status_bar.showMessage(
            tr("Голос выбран для озвучки", "The voice is selected for the stream")
            if accepted
            else tr(
                "Голос не применён. Проверьте, установлен ли он.",
                "The voice was not applied. Check that it is installed.",
            ),
            6500,
        )

    # -- status --------------------------------------------------------------

    def add_chat_message(self, message: PendingMessage) -> None:
        self.queue_panel.add_message(message)
        self.set_status(tr("Новое сообщение от {0}", "New message from {0}").format(message.user))

    def _session_status(self, _text: str, kind: str) -> None:
        # The text may hold a chat message, which has no place in a permanent status.
        labels = {
            "connecting": tr("Подключение к чату", "Connecting to the chat"),
            "connected": tr("Чат подключён", "The chat is connected"),
            "reconnecting": tr("Восстанавливаем соединение", "Reconnecting"),
            "idle": tr("Ожидаем сообщения", "Waiting for messages"),
            "playing": tr("Идёт озвучка", "Speaking"),
            "error": tr("Ошибка сессии", "Session error"),
            "stopped": tr("Сессия остановлена", "The session is stopped"),
            "paused": tr("Пауза", "Paused"),
        }
        if kind in labels:
            self.set_status(labels[kind])
            self.status_bar.clearMessage()

    def _retint_status(self) -> None:
        self.set_status(self.status_label.text(), self._status_color)

    def set_status(self, message: str, color: str = "") -> None:
        self._status_color = color
        self.status_label.setText(message)
        self.status_label.setToolTip(tooltip(message))
        valid = QColor(color)
        self.status_label.setStyleSheet(f"color: {valid.name()};" if valid.isValid() else "")
        lowered = message.lower()
        if valid.isValid():
            tone = valid.name()
        elif "ошиб" in lowered or "error" in lowered:
            tone = current_palette().ERROR
        elif "пауза" in lowered or "paused" in lowered:
            tone = current_palette().WARNING
        else:
            tone = current_palette().SUCCESS
        self._status_dot.setStyleSheet(f"color: {tone};")

    # -- closing -------------------------------------------------------------

    def _unfinished_work(self) -> str:
        """Ask the running work to stop and name the first one that has not yet."""
        if self._simple_window is not None and self._simple_window.twitch.asking:
            # Twitch may have replaced the token already; the new one still has to be saved.
            return tr("Завершение проверки Twitch…", "Finishing the Twitch check…")
        if self._simple_window is not None and not self._simple_window.close():
            return tr("Завершение сессии…", "Finishing the session…")
        preview = preview_controller()
        preview.cancel()
        if preview.playing or (self._phrase_page is not None and self._phrase_page.busy):
            return tr("Остановка звука…", "Stopping the sound…")
        if self._catalog_window is not None:
            from lindoma.ui.voice_catalog import request_catalog_shutdown

            if not request_catalog_shutdown():
                return tr("Завершение загрузок…", "Finishing the downloads…")
        return ""

    @override
    def closeEvent(self, a0: QCloseEvent | None) -> None:
        status = self._unfinished_work()
        if status:
            # The event loop has to keep running: the workers report their end through it.
            self.status_bar.showMessage(status)
            self._close_timer.start()
            if a0 is not None:
                a0.ignore()
            return
        self._close_timer.stop()
        for window in (self._catalog_window, self._settings_window, self.voice_picker):
            if window is not None:
                window.close()
        self._save_volume()
        super().closeEvent(a0)

    def _save_volume(self) -> None:
        try:
            save_session(master_volume=self.queue_panel.volume_slider.value())
        except OSError:
            # An unwritable profile must not keep the window open.
            self.status_bar.showMessage(
                tr("Громкость не удалось сохранить.", "The volume could not be saved.")
            )

    def _retry_close(self) -> None:
        if self._simple_window is None or not self._simple_window.running:
            self.close()
