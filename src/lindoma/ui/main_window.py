"""The primary desktop workspace and ownership of its auxiliary windows."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Never, TypedDict, Unpack, cast
from PyQt6.QtGui import QCloseEvent, QResizeEvent

if TYPE_CHECKING:
    from lindoma.core.runtime import PendingMessage, SimpleModeController
    from lindoma.voices.registry import VoiceRegistry
    from lindoma.ui.appearance import AppearanceDialog
    from lindoma.ui.manual_chat import ManualChat
    from lindoma.ui.simple_mode import SimpleModeWindow as _SimpleModeWindow
    from lindoma.ui.spoken_history import SpokenHistory
    from lindoma.ui.voice_catalog import VoiceCatalogWindow as _VoiceCatalogWindow
    from lindoma.ui.voice_picker import VoicePicker as _VoicePicker
    from lindoma.ui.rvc_voice_library import RvcVoiceLibrary
    from lindoma.tts._base_types import BaseEngine
    from lindoma.ui.voice_catalog import CatalogVoice
from collections.abc import Callable

from lindoma.ui.window_geometry import fit_initial
from lindoma.ui.i18n import configure, tr

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QLabel, QHBoxLayout, QMainWindow, QPushButton, QScrollArea, QSplitter, QStatusBar, QTabWidget, QVBoxLayout, QWidget

from lindoma.ui.preview_controller import preview_controller
from lindoma.ui.queue_panel import QueuePanel
from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.theme import current_palette, theme_manager
from lindoma.ui.lazy_page import LazyTabs
from lindoma.core.session_settings import load_session


def VoicePicker(*args: VoiceRegistry, **kwargs: VoiceRegistry) -> _VoicePicker:
    from lindoma.ui.voice_picker import VoicePicker as Picker
    return Picker(*args, **kwargs)


def SimpleModeWindow(controller: SimpleModeController | None = None, *, parent: QWidget | None = None,
                     settings_path: Path | None = None) -> _SimpleModeWindow:
    # This window is optional at startup; its runtime/chat imports can wait.
    from lindoma.ui.simple_mode import SimpleModeWindow as Window
    return Window(controller, parent=parent, settings_path=settings_path)


class _CatalogWindowOptions(TypedDict, total=False):
    entries: list[CatalogVoice] | None
    piper_engine: BaseEngine | None
    edge_engine: BaseEngine | None
    kokoro_engine: BaseEngine | None
    silero_engine: BaseEngine | None
    player: Callable[[bytes], None] | None
    cache_dir: Path | None
    previews_dir: Path | None
    parent: QWidget | None


def VoiceCatalogWindow(*args: Never, **kwargs: Unpack[_CatalogWindowOptions]) -> _VoiceCatalogWindow:
    from lindoma.ui.voice_catalog import VoiceCatalogWindow as Window
    return Window(*args, **kwargs)


def request_catalog_shutdown() -> bool:
    # If the catalog module was never imported, it cannot own any workers.
    import sys
    module = sys.modules.get("lindoma.ui.voice_catalog")
    return module.request_catalog_shutdown() if module is not None else True


class MainWindow(QMainWindow):
    """Desktop workspace: live queue plus shortcuts to voices and session setup."""

    def __init__(self, registry: VoiceRegistry, *, settings_path: Path | None=None) -> None:
        super().__init__()
        configure(settings_path)
        self._registry = registry
        self._settings_path = settings_path
        self._saved_session = load_session(settings_path)
        self._manual_chat: ManualChat | None = None
        self._voice_picker: _VoicePicker | None = None
        self._spoken_history: SpokenHistory | None = None
        from lindoma.core.build_identity import portable_build_id
        build = portable_build_id()
        self.setWindowTitle((build or "Lindoma") + " — Multi-Engine Chat TTS")
        fit_initial(self, 1000, 740)
        self._catalog_window: _VoiceCatalogWindow | None = None
        self._simple_window: _SimpleModeWindow | None = None
        self._waiting_for_children = False
        self._appearance_window: AppearanceDialog | None = None
        self._account_summary: str | None = None
        self._status_color = ""
        self._status_is_error = False
        theme_manager().load(settings_path)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._setup_ui()
        theme_manager().changed.connect(self._retint_status)

    def _open_accounts(self) -> None:
        self._open_settings()
        self._appearance_window.navigate("chat", "connections")

    def _open_settings(self) -> None:
        from lindoma.ui.appearance import AppearanceDialog
        if self._appearance_window is None:
            self._appearance_window = AppearanceDialog(self, settings_path=self._settings_path)
            pane = self._appearance_window.connections
            for button in (pane.login, pane.code, pane.twitch):
                button.hide()
            pane.bound = True
            pane.rows.addWidget(self._simple_window.account_tools, 4, 0)
            self._simple_window.account_tools.show()
            self._appearance_window.connections.twitch_requested.connect(self._open_twitch)
            self._appearance_window.connections.login_requested.connect(lambda: self._start_twitch_login("pkce"))
            self._appearance_window.connections.code_requested.connect(lambda: self._start_twitch_login("device"))
            self._appearance_window.connections.youtube_requested.connect(self._open_youtube)
            self._appearance_window.test_limit_saved.connect(self._test_limit_saved)
            self._appearance_window.audio_requested.connect(self._open_audio)
            self._appearance_window.focus_requested.connect(self._open_focus)
            self._appearance_window.mixed_requested.connect(self._open_mixed)
            self._appearance_window.connection_policy_changed.connect(self._refresh_connection_policy)
            self._appearance_window.connections.chat.setText(self.connections.chat.text())
            if self._account_summary:
                self._appearance_window.connections.set_account(self._account_summary)
            self._appearance_window.catalog_requested.connect(self._open_cis_catalog)
            self._appearance_window.plugin_changed.connect(self._sync_rvc_tab)
        elif not self._appearance_window.isVisible():
            self._appearance_window.reload_plugins_if_built()
        self._simple_window.refresh_connection_policy()
        self._appearance_window.connections.set_saved(self._simple_window._account_configured)
        self._present(self._appearance_window)

    def _open_plugins(self) -> None:
        self._open_settings()
        self._appearance_window.navigate("voice", "effects")

    def _sync_rvc_tab(self) -> None:
        from lindoma.plugins.audio import read_plugin_settings
        try:
            active = read_plugin_settings().enabled
        except (ValueError, OSError):
            active = False
        if active and self.rvc_library is None:
            from lindoma.ui.rvc_voice_library import RvcVoiceLibrary
            self.rvc_library = RvcVoiceLibrary()
            self.rvc_library.test_chat.connect(lambda: self.tabs.setCurrentWidget(self.manual_chat))
            self.rvc_library.model_changed.connect(self._rvc_selected)
            self.tabs.addTab(self.rvc_library, tr("Голоса RVC", "RVC voices"))
        if active:
            self.rvc_library.refresh()
        elif self.rvc_library is not None:
            self.tabs.removeTab(self.tabs.indexOf(self.rvc_library))
            self.rvc_library.deleteLater()
            self.rvc_library: RvcVoiceLibrary | None = None

    def _rvc_selected(self) -> None:
        if self._appearance_window is not None:
            self._appearance_window.reload_plugins_if_built()

    def _retint_status(self) -> None:
        self.set_status(self.status_label.text(), self._status_color, error=self._status_is_error)

    def _setup_ui(self) -> None:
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
            logo.setPixmap(px.scaled(44, 44, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation))
            masthead.addWidget(logo)
        brand = QVBoxLayout()
        brand.setSpacing(0)
        title = QLabel("Lindoma")
        title.setProperty("role", "title")
        brand.addWidget(title)
        caption = QLabel(tr('Озвучка чата', 'Chat text to speech'))
        caption.setProperty("role", "muted")
        brand.addWidget(caption)
        masthead.addLayout(brand)
        masthead.addStretch(1)
        self.settings_button = QPushButton(tr('Настройки', 'Settings'))
        self.settings_button.setAccessibleName(tr('Настройки приложения', 'Application settings'))
        self.settings_button.setObjectName("settings-button")
        self.settings_button.setToolTip(tr('Подключения, фильтры чата, звук, язык, оформление и плагины', 'Connections, chat filters, sound, language, appearance and plugins'))
        self.settings_button.clicked.connect(self._open_settings)
        plugins = QPushButton(tr("Плагины", "Plugins"))
        plugins.setObjectName("plugins-button")
        plugins.clicked.connect(self._open_plugins)
        masthead.addWidget(plugins)
        masthead.addWidget(self.settings_button)
        layout.addLayout(masthead)

        from lindoma.ui.appearance import ConnectionsPanel
        self.connections = ConnectionsPanel(self)
        self.connections.hide()
        self.connections.twitch_requested.connect(self._open_twitch)
        self.connections.login_requested.connect(lambda: self._start_twitch_login("pkce"))
        self.connections.code_requested.connect(lambda: self._start_twitch_login("device"))
        self.connections.youtube_requested.connect(self._open_youtube)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setObjectName("main-splitter")
        self.splitter.setHandleWidth(3)
        self.splitter.setChildrenCollapsible(False)
        def panel(name: str, heading: str, subtitle: str) -> tuple[QVBoxLayout, QLabel]:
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
        self._stream_host = True
        self._simple_window = SimpleModeWindow(parent=self, settings_path=self._settings_path)
        self._simple_window.account_requested.connect(self._open_accounts)
        self._simple_window.signed_in.connect(self._return_after_sign_in)
        self._simple_window.setWindowFlags(Qt.WindowType.Widget)
        self._simple_window.setMinimumSize(346, 360)
        self._simple_window.catalog_requested.connect(self._open_voice_catalog)
        self.splitter.addWidget(self._simple_window)
        right, self._queue_hint = panel("right-panel", tr('Очередь озвучки', 'Speech queue'),
            tr('Чат не подключён', 'Chat disconnected'))
        self.queue_panel = QueuePanel(self._registry)
        if hasattr(self.queue_panel, "set_controls_enabled"):
            self.queue_panel.set_controls_enabled(False)
            # Same initial master gain as SimpleMode and the preview channel.
            self.queue_panel.reflect_master_volume(self._saved_session.master_volume)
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
        self.workspace.setAccessibleName(tr('Рабочая область', 'Workspace'))
        self.workspace.setFrameShape(QFrame.Shape.NoFrame)
        self.workspace.setWidgetResizable(True)
        stream_page = QWidget()
        stream_layout = QVBoxLayout(stream_page)
        stream_layout.setContentsMargins(0, 0, 0, 0)

        stream_layout.addWidget(self.splitter, 1)
        self.workspace.setWidget(stream_page)
        self.tabs = LazyTabs()
        self.tabs.setObjectName("workspace-tabs")
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self.workspace, tr('Озвучка трансляции', 'Stream speech'))
        self._manual_page = self.tabs.add_lazy(self._build_manual_chat, tr('Тестовый чат', 'Test chat'))
        self._library_page = self.tabs.add_lazy(self._build_library, tr("Библиотека голосов", "Voice library"))
        self.catalog_page = QScrollArea()
        self.catalog_page.setWidgetResizable(True)
        self.tabs.addTab(self.catalog_page, tr("Каталог", "Catalog"))
        self._history_page = self.tabs.add_lazy(self._build_history, tr("История озвучки", "Spoken history"))
        self._catalog_target = self.workspace
        self._previous_page = self.workspace
        self.tabs.currentChanged.connect(self._workspace_changed)
        self.rvc_library = None
        self._sync_rvc_tab()
        layout.addWidget(self.tabs, 1)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self._status_dot = QLabel("●")
        self._status_dot.setStyleSheet(f"color: {current_palette().SUCCESS};")
        self.status_label = plain(QLabel(tr('Готов к работе', 'Ready')))
        self.status_label.setAccessibleName(tr('Состояние Lindoma', 'Lindoma status'))
        self.status_label.setMaximumWidth(300)
        self.status_bar.addPermanentWidget(self._status_dot)
        self.status_bar.addPermanentWidget(self.status_label)
        # The stream already shows connection state next to the queue.

        self._bind_stream()
        # Moving the library to a lazy page must not change explicit refresh-on-start.
        from lindoma.core.privacy import edge_refresh_enabled
        from lindoma.voices.registry import VoiceRegistry
        if isinstance(self._registry, VoiceRegistry) and edge_refresh_enabled():
            self._edge_refresh_done = self._registry.start_edge_refresh()
            self._edge_timer = QTimer(self)
            self._edge_timer.timeout.connect(self._edge_refreshed)
            self._edge_timer.start(150)

    def _edge_refreshed(self) -> None:
        if self._edge_refresh_done.is_set():
            self._edge_timer.stop()
            if self._registry.edge_catalog_refreshed:
                self._simple_window.refresh_voices()
                if self._manual_chat is not None:
                    self._manual_chat.refresh()

    def _build_manual_chat(self) -> ManualChat:
        from lindoma.ui.manual_chat import ManualChat
        self._manual_chat = ManualChat(self._registry, self.tabs, settings_path=self._settings_path)
        self._manual_chat.open_catalog.connect(self._open_voice_catalog)
        return self._manual_chat

    @property
    def manual_chat(self) -> ManualChat:
        return self._manual_page.ensure_built()

    def _build_library(self) -> QScrollArea:
        self._voice_picker = VoicePicker(self._registry)
        self.use_voice = QPushButton(tr("Выбрать для трансляции", "Use for stream"))
        self.use_voice.setProperty("role","accent")
        self.use_voice.setEnabled(False)
        self.use_voice.clicked.connect(self._use_library_voice)
        self._voice_picker.can_apply.connect(self.use_voice.setEnabled)
        library = QScrollArea()
        library.setWidgetResizable(True)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.addWidget(self._voice_picker, 1)
        layout.addWidget(self.use_voice)
        library.setWidget(body)
        return library

    @property
    def voice_picker(self) -> _VoicePicker:
        if self._voice_picker is None:
            self._library_page.ensure_built()
        return cast("_VoicePicker", self._voice_picker)

    @voice_picker.setter
    def voice_picker(self, picker: _VoicePicker | None) -> None:
        self._voice_picker = picker

    def _build_history(self) -> SpokenHistory:
        from lindoma.ui.spoken_history import SpokenHistory
        self._spoken_history = SpokenHistory(self._simple_window.controller, self.tabs)
        return self._spoken_history

    @property
    def spoken_history(self) -> SpokenHistory:
        return self._history_page.ensure_built()

    def _test_limit_saved(self, value: int) -> None:
        if self._manual_chat is not None:
            self._manual_chat.set_text_limit(value)

    def _workspace_changed(self, _index: int) -> None:
        # Only the stream workspace owns platform connections. Leave vertical
        # space for the composer/history and plugin tools on other pages.
        page = self.tabs.currentWidget()
        if self._manual_chat is not None:
            self._manual_chat.activate(page is self._manual_chat)
        if page is self.catalog_page:
            self._catalog_target = self._manual_chat if self._previous_page is self._manual_chat else self.workspace
            self._load_catalog()
        self._previous_page = page

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        if hasattr(self, "splitter"):
            panels_width = sum(self.splitter.widget(i).minimumSizeHint().width()
                               for i in range(self.splitter.count()))
            # Keep some room for scrollbar/frame on non-overlay platforms.
            threshold = max(800, panels_width + self.splitter.handleWidth() + 52)
            orientation = Qt.Orientation.Vertical if self.width() < threshold else Qt.Orientation.Horizontal
            if self.splitter.orientation() != orientation:
                self.splitter.setOrientation(orientation)
                self.splitter.setSizes([460, 500])

    def add_chat_message(self, message: PendingMessage) -> None:
        self.queue_panel.add_message(message)
        self.set_status(tr("Новое сообщение от {0}", "New message from {0}").format(message.user))

    def _open_cis_catalog(self) -> None:
        self._open_voice_catalog()
        self._catalog_window.show_cis_pack()

    def _open_voice_catalog(self) -> None:
        self.tabs.setCurrentWidget(self.catalog_page)
        self._present(self)

    def _load_catalog(self) -> None:
        if self._manual_chat is not None:
            self._manual_chat.cancel_prepare()
        if self._catalog_window is None:
            self._catalog_window = VoiceCatalogWindow(parent=self)
            self._catalog_window.voice_installed.connect(self._on_catalog_voice_installed)
            self._catalog_window.voice_selected.connect(self._on_catalog_voice_selected)
            self._catalog_window.setWindowFlags(Qt.WindowType.Widget)
            self.catalog_page.setWidget(self._catalog_window)
            self._catalog_window.show()

    @staticmethod
    def _present(window: QWidget) -> None:
        if window.isMinimized():
            window.showNormal()
        else:
            window.show()
        window.raise_()
        window.activateWindow()

    def _refresh_connection_policy(self) -> None:
        self.connections.refresh_policy()
        if self._manual_chat is not None:
            self._manual_chat._sync()
        if self._appearance_window is not None:
            self._appearance_window.connections.refresh_policy()
        if self._simple_window is not None and hasattr(self._simple_window, "refresh_connection_policy"):
            self._simple_window.refresh_connection_policy()

    def _twitch_entry_failed(self) -> None:
        message = tr("Не удалось открыть вход в Twitch. Проверьте раздел «Подключения».",
                     "Could not open Twitch sign-in. Check Connections.")
        self.statusBar().showMessage(message)
        self.connections.set_account(message)
        if self._appearance_window is not None:
            self._appearance_window.connections.set_account(message)

    def _open_twitch(self) -> bool:
        try:
            self._open_simple_mode()
            self._simple_window.open_twitch_connection()
        except Exception:
            self._twitch_entry_failed()
            return False
        return True

    def _start_twitch_login(self, flow: str) -> None:
        if not self._open_twitch():
            return
        try:
            self._simple_window.start_twitch_login(flow)
        except Exception:
            self._twitch_entry_failed()

    def _open_youtube(self) -> None:
        self._open_simple_mode()
        self._simple_window.open_youtube_connection()

    def _open_audio(self) -> None:
        self._open_simple_mode()
        self._simple_window.open_audio_settings()

    def _open_focus(self) -> None:
        self._open_simple_mode()
        focus = self._simple_window.focus_settings
        focus.configure.setChecked(True)
        self._simple_window._show_control(focus.configure)

    def _open_mixed(self) -> None:
        self.tabs.setCurrentWidget(self.manual_chat)
        self._present(self)
        chat = self.manual_chat
        (chat.mixed_ok if chat.mixed_ok.isVisible() else chat.voice).setFocus(Qt.FocusReason.OtherFocusReason)

    def _account_changed(self, summary: str) -> None:
        self._account_summary = summary
        self.connections.set_account(summary)
        if self._appearance_window is not None:
            self._appearance_window.connections.set_account(summary)
            self._appearance_window.connections.set_saved(self._simple_window._account_configured)

    def _return_after_sign_in(self) -> None:
        if self._appearance_window is not None:
            self._appearance_window.close()
        self._open_simple_mode()

    def _open_simple_mode(self) -> None:
        self.tabs.setCurrentWidget(self.workspace)
        self._refresh_connection_policy()
        self.raise_()
        self.activateWindow()

    def _bind_stream(self) -> None:
        import weakref
        preview_controller().stream_window = weakref.ref(cast("_SimpleModeWindow", self._simple_window))
        master = self.queue_panel.volume_slider.value()
        if hasattr(self._simple_window, "twitch_connection_changed"):
            self._simple_window.twitch_connection_changed.connect(self._account_changed)
            self._account_changed(self._simple_window.twitch_connection_summary())
        if hasattr(self._simple_window, "set_voice_registry"):
            self._simple_window.set_voice_registry(self._registry)
        if hasattr(self.queue_panel, "set_controller"):
            # The user can set a quiet preview level before opening
            # session settings; don't replace it with SimpleMode's default.
            self._simple_window.controller.set_volume(master / 100.0)
            self._simple_window.reflect_master_volume(master)
            self.queue_panel.set_controller(self._simple_window.controller)
            self.queue_panel.volume_slider.valueChanged.connect(self._simple_window.reflect_master_volume)
            if hasattr(self._simple_window, "master_volume_changed"):
                self._simple_window.master_volume_changed.connect(self.queue_panel.reflect_master_volume)
            self.queue_panel.set_controls_enabled(True)

        if hasattr(self._simple_window, "_bridge"):
            self._simple_window._bridge.status.connect(self._session_status)
            if hasattr(self.queue_panel, "sync_playback_state"):
                self._simple_window._bridge.status.connect(self.queue_panel.sync_playback_state)
        self._queue_hint.setText(tr("Чат не подключён", "Chat disconnected"))
        self._refresh_connection_policy()

    def _session_status(self, text: str, kind: str) -> None:
        # Do not place unbounded chat text in the permanent status bar.
        labels = {"connecting": tr('Подключение к чату', 'Connecting to chat'), "connected": tr('Чат подключён', 'Chat connected'),
                  "reconnecting": tr('Восстанавливаем соединение', 'Reconnecting'), "idle": tr('Ожидаем сообщения', 'Waiting for messages'),
                  "playing": tr('Идёт озвучка', 'Speaking'), "error": tr('Сбой озвучки', 'Speech issue'),
                  "terminal_error": tr("Сессия прервана", "Session interrupted"),
                  "stopped": tr('Сессия остановлена', 'Session stopped'), "paused": tr('Пауза', 'Paused')}
        if kind in ("connecting", "connected", "reconnecting", "terminal_error", "stopped"):
            # Only the controller's sanitized terminal message may enter this label.
            detail = text[:320] if kind == "terminal_error" else labels[kind]
            self.connections.chat.setText(tr("Сессия чата: ", "Chat session: ") + detail)
            if hasattr(self, "_queue_hint"):
                self._queue_hint.setText(detail)
            if self._appearance_window is not None:
                self._appearance_window.connections.chat.setText(self.connections.chat.text())
        if kind in labels:
            if kind in ("error", "terminal_error"):
                self.set_status(labels[kind], error=True)
            else:
                self.set_status(labels[kind])
            self.status_bar.clearMessage()

    def _on_catalog_voice_installed(self, voice_id: str) -> None:
        if self._manual_chat is not None:
            self._manual_chat.refresh()
        if self._simple_window is not None:
            self._simple_window.refresh_voices()
        if self._voice_picker is not None:
            self._voice_picker.refresh_voices()

    def _use_library_voice(self) -> None:
        if self.voice_picker._update_actions():
            self._on_catalog_voice_selected(self.voice_picker._current_voice_id)
        else:
            self.use_voice.setEnabled(False)

    def _on_catalog_voice_selected(self, voice_id: str | None) -> None:
        if not voice_id:
            return
        if self.tabs.currentWidget() is self.catalog_page:
            self.tabs.setCurrentWidget(self._catalog_target)
        if self._manual_chat is not None and self.tabs.currentWidget() is self._manual_chat:
            self._manual_chat.select_voice(voice_id)
            return
        self._apply_selected_voice(voice_id)

    def _apply_selected_voice(self, voice_id: str) -> bool:
        accepted = self._simple_window.select_voice(voice_id)
        if accepted is None:
            self.tabs.setCurrentWidget(self.workspace)
            self._simple_window.reveal_voice()
            self.status_bar.showMessage(tr('Обновляется список голосов…', 'Refreshing available voices…'), 4000)
            return False
        if accepted:
            self.tabs.setCurrentWidget(self.workspace)
            self._simple_window.reveal_voice()
            return True
        self.status_bar.showMessage(tr("Голос недоступен. Проверьте установку в каталоге.", "Voice unavailable. Check installation in the catalog."), 6500)
        return bool(accepted)

    def set_status(self, message: str, color: str="", *, error: bool=False) -> None:
        self._status_is_error = error
        self._status_color = color
        if error:
            color = current_palette().ERROR
        self.status_label.setText(message)
        self.status_label.setToolTip(tooltip(message))
        valid = QColor(color) if color else None
        self.status_label.setStyleSheet(f"color: {valid.name()};" if valid and valid.isValid() else "")
        if valid and valid.isValid():
            tone = valid.name()
        elif tr('ошиб', 'error') in message.lower():
            tone = current_palette().ERROR
        elif tr('пауза', 'pause') in message.lower() or tr('пуста', 'empty') in message.lower():
            tone = current_palette().WARNING
        else:
            tone = current_palette().SUCCESS
        self._status_dot.setStyleSheet(f"color: {tone};")

    def _wait_to_close(self, event: QCloseEvent | None, status: str) -> None:
        """Keep the GUI event loop alive while owned workers finish cleanup."""
        cast(QCloseEvent, event).ignore()
        self.status_bar.showMessage(status)
        if not self._waiting_for_children:
            self._waiting_for_children = True
            self._close_timer = QTimer(self)
            self._close_timer.setInterval(100)
            self._close_timer.timeout.connect(self._retry_close)
            self._close_timer.start()

    def closeEvent(self, event: QCloseEvent | None) -> None:
        # Wait asynchronously for the session and trusted staged downloads. The
        # window remains alive during the bounded cooperative cancellation period.
        if self._simple_window is not None and not self._simple_window.close():
            self._wait_to_close(event, tr('Завершение сессии…', 'Ending session…'))
            return
        preview = preview_controller()
        preview.cancel()
        if preview.busy or preview.playing:
            self._wait_to_close(event, tr('Остановка звука…', 'Stopping audio…'))
            return
        if not request_catalog_shutdown():
            self._wait_to_close(event, tr('Завершение загрузок…', 'Finishing downloads…'))
            return
        if self._catalog_window is not None:
            self._catalog_window.close()
        if self._appearance_window is not None:
            self._appearance_window.close()
        if self._voice_picker is not None:
            self._voice_picker.close()
        if self._waiting_for_children:
            self._close_timer.stop()
            self._waiting_for_children = False
        super().closeEvent(event)

    def _retry_close(self) -> None:
        if getattr(self._simple_window, "_running", False):
            return
        self.close()
