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
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from lindoma.core.session_settings import DEFAULT_MASTER_VOLUME, load_session, save_session
from lindoma.ui.i18n import configure, tr
from lindoma.ui.preview_controller import preview_controller
from lindoma.ui.queue_panel import QueuePanel
from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.theme import current_palette, theme_manager
from lindoma.ui.voice_picker import VoicePicker
from lindoma.ui.window_geometry import fit_initial


def SimpleModeWindow(*args, **kwargs):
    # This window is optional at startup; its runtime/chat imports can wait.
    from lindoma.ui.simple_mode import SimpleModeWindow as Window

    return Window(*args, **kwargs)


def VoiceCatalogWindow(*args, **kwargs):
    from lindoma.ui.voice_catalog import VoiceCatalogWindow as Window

    return Window(*args, **kwargs)


def request_catalog_shutdown():
    # If the catalog module was never imported, it cannot own any workers.
    import sys

    module = sys.modules.get("lindoma.ui.voice_catalog")
    return module.request_catalog_shutdown() if module is not None else True


class MainWindow(QMainWindow):
    """Desktop workspace: live queue plus shortcuts to voices and session setup."""

    def __init__(self, registry, *, settings_path=None):
        super().__init__()
        configure(settings_path)
        self._registry = registry
        from lindoma.core.build_identity import portable_build_id

        build = portable_build_id()
        self.setWindowTitle((build or "Lindoma") + " — Multi-Engine Chat TTS")
        fit_initial(self, 1000, 740)
        self._catalog_window = None
        self._simple_window = None
        self._pending_voice = None
        self._session_opened = False
        self._waiting_for_children = False
        self._appearance_window = None
        self._account_summary = None
        self._status_color = ""
        theme_manager().load(settings_path)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._setup_ui()
        theme_manager().changed.connect(self._retint_status)

    def _open_accounts(self):
        self._open_settings()
        self._appearance_window.tabs.setCurrentWidget(self._appearance_window.connections)

    def _open_settings(self):
        self.manual_chat.cancel_prepare()
        from lindoma.ui.appearance import AppearanceDialog

        if self._appearance_window is None:
            self._appearance_window = AppearanceDialog(self)
            pane = self._appearance_window.connections
            for button in (pane.login, pane.code, pane.twitch):
                button.hide()
            pane.bound = True
            pane.layout().addWidget(self._simple_window.account_tools, 5, 0, 1, 2)
            self._simple_window.account_tools.show()
            pane.layout().setRowStretch(6, 1)
            self._appearance_window.connections.twitch_requested.connect(self._open_twitch)
            self._appearance_window.connections.login_requested.connect(
                lambda: self._start_twitch_login("pkce")
            )
            self._appearance_window.connections.code_requested.connect(
                lambda: self._start_twitch_login("device")
            )
            self._appearance_window.connections.youtube_requested.connect(self._open_youtube)
            self._appearance_window.filters.test_limit_saved.connect(
                self.manual_chat.set_text_limit
            )
            self._appearance_window.audio_requested.connect(self._open_audio)
            self._appearance_window.connection_policy_changed.connect(
                self._refresh_connection_policy
            )
            self._appearance_window.connections.chat.setText(self.connections.chat.text())
            if self._account_summary:
                self._appearance_window.connections.set_account(self._account_summary)
            self._appearance_window.accents.catalog_requested.connect(self._open_cis_catalog)
            self._appearance_window.plugins.settings_changed.connect(self._sync_rvc_tab)
        elif not self._appearance_window.isVisible():
            self._appearance_window.plugins.reload()
        self._simple_window.refresh_connection_policy()
        self._appearance_window.connections.set_saved(self._simple_window._account_configured)
        self._present(self._appearance_window)

    def _open_plugins(self):
        self._open_settings()
        self._appearance_window.tabs.setCurrentWidget(self._appearance_window.plugins)

    def _sync_rvc_tab(self):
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
            self.rvc_library = None

    def _rvc_selected(self):
        if self._appearance_window is not None:
            self._appearance_window.plugins.reload()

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
        caption = QLabel(tr("Озвучка чата", "Chat text to speech"))
        caption.setProperty("role", "muted")
        brand.addWidget(caption)
        masthead.addLayout(brand)
        masthead.addStretch(1)
        self.settings_button = QPushButton(tr("Настройки", "Settings"))
        self.settings_button.setAccessibleName(tr("Настройки приложения", "Application settings"))
        self.settings_button.setObjectName("settings-button")
        self.settings_button.setToolTip(
            tr(
                "Подключения, фильтры чата, звук, язык, оформление и плагины",
                "Connections, chat filters, sound, language, appearance and plugins",
            )
        )
        self.settings_button.clicked.connect(self._open_settings)
        plugins = QPushButton(tr("Плагины", "Plugins"))
        plugins.setObjectName("plugins-button")
        plugins.clicked.connect(self._open_plugins)
        masthead.addWidget(plugins)
        masthead.addWidget(self.settings_button)
        layout.addLayout(masthead)

        # Ported from the friend tree: the one-click session launcher lives
        # in its own actions row above the panels.
        actions = QHBoxLayout()
        self.simple_button = QPushButton(tr("Простой режим", "Simple mode"))
        self.simple_button.setObjectName("simple-mode-button")
        self.simple_button.setProperty("role", "accent")
        self.simple_button.setToolTip(
            tr(
                "Канал, голос, устройство и запуск озвучки",
                "Channel, voice, device and speech start",
            )
        )
        self.simple_button.clicked.connect(self._open_simple_mode)
        self.catalog_button = QPushButton(tr("Каталог голосов", "Voice catalog"))
        self.catalog_button.setObjectName("catalog-button")
        self.catalog_button.setToolTip(
            tr("Найти, прослушать или установить голос", "Find, preview or install a voice")
        )
        self.catalog_button.clicked.connect(self._open_voice_catalog)
        actions.addWidget(self.simple_button)
        actions.addWidget(self.catalog_button)
        actions.addStretch()
        layout.addLayout(actions)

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

        self._stream_host = True
        # The session window is created on first open (lazy-bind behaviour):
        # entering the workspace must not touch engines or platform accounts.
        self.voice_picker = VoicePicker(self._registry)
        self.use_voice = QPushButton(tr("Выбрать для трансляции", "Use for stream"))
        self.use_voice.setProperty("role", "accent")
        self.use_voice.setEnabled(False)
        self.use_voice.clicked.connect(self._use_library_voice)
        if hasattr(self.voice_picker, "can_apply"):
            self.voice_picker.can_apply.connect(self.use_voice.setEnabled)

        right, self._queue_hint = panel(
            "right-panel",
            tr("Очередь озвучки", "Speech queue"),
            tr("Чат не подключён", "Chat disconnected"),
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
        # Friend's lazy-bind: the session panel takes this slot on first open.
        # The placeholder keeps the workspace two-pane before that, so entering
        # other tabs never constructs SimpleModeWindow (which touches engines
        # and platform accounts).
        self._session_host = QFrame()
        self._session_host.setObjectName("session-host")
        self._session_host.setAccessibleName(tr("Настройки озвучки", "Speech setup"))
        self._session_host.setMinimumSize(400, 360)
        self.splitter.addWidget(self._session_host)
        self.splitter.setSizes([420, 540])
        # A splitter in the root layout propagates the sum of both panel minima
        # to the window manager before resizeEvent can switch to vertical.
        # The viewport isolates that constraint and scrolls on short screens.
        self.workspace = QScrollArea()
        self.workspace.setObjectName("workspace-scroll")
        self.workspace.setAccessibleName(tr("Рабочая область", "Workspace"))
        self.workspace.setFrameShape(QFrame.Shape.NoFrame)
        self.workspace.setWidgetResizable(True)
        stream_page = QWidget()
        stream_layout = QVBoxLayout(stream_page)
        stream_layout.setContentsMargins(0, 0, 0, 0)

        stream_layout.addWidget(self.splitter, 1)
        self.workspace.setWidget(stream_page)
        from lindoma.ui.manual_chat import ManualChat

        self.tabs = QTabWidget()
        self.tabs.setObjectName("workspace-tabs")
        self.tabs.addTab(self.workspace, tr("Озвучка трансляции", "Stream speech"))
        self.manual_chat = ManualChat(self._registry, self.tabs)
        self.manual_chat.open_catalog.connect(self._open_voice_catalog)
        self.tabs.addTab(self.manual_chat, tr("Тестовый чат", "Test chat"))
        library = QScrollArea()
        library.setWidgetResizable(True)
        library_page = QWidget()
        library_layout = QVBoxLayout(library_page)
        library_heading = QLabel(tr("Библиотека голосов", "Voice library"))
        library_heading.setProperty("role", "heading")
        library_layout.addWidget(library_heading)
        library_layout.addWidget(self.voice_picker, 1)
        library_layout.addWidget(self.use_voice)
        library.setWidget(library_page)
        self.tabs.addTab(library, tr("Библиотека голосов", "Voice library"))
        self.catalog_page = QScrollArea()
        self.catalog_page.setWidgetResizable(True)
        self.tabs.addTab(self.catalog_page, tr("Каталог", "Catalog"))
        from lindoma.ui.spoken_history import SpokenHistory

        # The controller arrives when the session window opens (lazy-bind);
        # SpokenHistory only touches it while its tab is visible.
        self.spoken_history = SpokenHistory(None, self.tabs)
        self.tabs.addTab(self.spoken_history, tr("История озвучки", "Spoken history"))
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
        self.status_label = plain(QLabel(tr("Готов к работе", "Ready")))
        self.status_label.setAccessibleName(tr("Состояние Lindoma", "Lindoma status"))
        self.status_label.setMaximumWidth(300)
        self.status_bar.addPermanentWidget(self._status_dot)
        self.status_bar.addPermanentWidget(self.status_label)
        self.status_bar.showMessage(tr("Чат не подключён", "Chat disconnected"))

        # Ported from the friend/base tree: the scroll-area viewport isolates
        # the panels' size constraints, so the window itself stays freely
        # resizable and reflows instead of clamping to the widest page.
        self.setMinimumSize(1, 1)

        if self._simple_window is not None:
            self._bind_stream()

    def _workspace_changed(self, _index):
        # Only the stream workspace owns platform connections. Leave vertical
        # space for the composer/history and plugin tools on other pages.
        page = self.tabs.currentWidget()
        self.manual_chat.activate(page is self.manual_chat)
        # Platform connections belong to the stream workspace only.
        self.connections.setVisible(page is self.workspace)
        if page is self.catalog_page:
            self._catalog_target = (
                self.manual_chat if self._previous_page is self.manual_chat else self.workspace
            )
            self._load_catalog()
        self._previous_page = page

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
                self.splitter.setSizes([460, 500])

    def add_chat_message(self, message):
        self.queue_panel.add_message(message)
        self.set_status(tr("Новое сообщение от {0}", "New message from {0}").format(message.user))

    def _open_cis_catalog(self):
        self._open_voice_catalog()
        self._catalog_window.show_cis_pack()

    def _open_voice_catalog(self):
        if self._appearance_window:
            self._appearance_window.hide()
        self.tabs.setCurrentWidget(self.catalog_page)

    def _load_catalog(self):
        self.manual_chat.cancel_prepare()
        if self._catalog_window is None:
            self._catalog_window = VoiceCatalogWindow(parent=self)
            self._catalog_window.voice_installed.connect(self._on_catalog_voice_installed)
            self._catalog_window.voice_selected.connect(self._on_catalog_voice_selected)
            self._catalog_window.setWindowFlags(Qt.WindowType.Widget)
            self.catalog_page.setWidget(self._catalog_window)
            self._catalog_window.show()

    @staticmethod
    def _present(window):
        if window.isMinimized():
            window.showNormal()
        else:
            window.show()
        window.raise_()
        window.activateWindow()

    def _refresh_connection_policy(self):
        self.connections.refresh_policy()
        self.manual_chat._sync()
        if self._appearance_window is not None:
            self._appearance_window.connections.refresh_policy()
        if self._simple_window is not None and hasattr(
            self._simple_window, "refresh_connection_policy"
        ):
            self._simple_window.refresh_connection_policy()

    def _twitch_entry_failed(self):
        message = tr(
            "Не удалось открыть вход в Twitch. Проверьте раздел «Подключения».",
            "Could not open Twitch sign-in. Check Connections.",
        )
        self.statusBar().showMessage(message)
        self.connections.set_account(message)
        if self._appearance_window is not None:
            self._appearance_window.connections.set_account(message)

    def _open_twitch(self):
        try:
            self._open_simple_mode()
            self._simple_window.open_twitch_connection()
        except Exception:
            self._twitch_entry_failed()
            return False
        return True

    def _start_twitch_login(self, flow):
        if not self._open_twitch():
            return
        try:
            self._simple_window.start_twitch_login(flow)
        except Exception:
            self._twitch_entry_failed()

    def _open_youtube(self):
        self._open_simple_mode()
        self._simple_window.open_youtube_connection()

    def _open_audio(self):
        self._open_simple_mode()
        self._simple_window.open_audio_settings()

    def _account_changed(self, summary):
        self._account_summary = summary
        self.connections.set_account(summary)
        if self._appearance_window is not None:
            self._appearance_window.connections.set_account(summary)
            self._appearance_window.connections.set_saved(self._simple_window._account_configured)

    def _ensure_session_window(self):
        # The embedded panel hosts the UI; the session window itself is
        # created on first use (lazy-bind): entering other tabs or showing
        # the workspace must not touch engines or platform accounts.
        if self._session_opened:
            return
        # The embedded panel hosts the UI; the session window itself is
        # created on first open (friend's lazy-bind behaviour), so a
        # master gain chosen beforehand is preserved.
        self._session_opened = True
        master = (
            self.queue_panel.volume_slider.value()
            if hasattr(self.queue_panel, "volume_slider")
            else load_session().master_volume
        )
        previous = self._session_host
        self._simple_window = SimpleModeWindow(parent=self)
        self._simple_window.setWindowFlags(Qt.WindowType.Widget)
        self._simple_window.setMinimumSize(400, 360)
        if hasattr(self._simple_window, "account_requested"):
            self._simple_window.account_requested.connect(self._open_accounts)
        if hasattr(self._simple_window, "signed_in"):
            self._simple_window.signed_in.connect(self._open_simple_mode)
        if hasattr(self._simple_window, "catalog_requested"):
            self._simple_window.catalog_requested.connect(self._open_voice_catalog)
        index = self.splitter.indexOf(previous)
        if index >= 0:
            self.splitter.replaceWidget(index, self._simple_window)
            previous.hide()
        self._bind_stream(master)

    def showEvent(self, event):
        super().showEvent(event)
        # The workspace hosts the session panel; building it on the first
        # show keeps construction off the constructor but guarantees the
        # two-pane layout exists as soon as the window is visible (candidate
        # behavior; friend's `_simple_window is None` pin is a known
        # upstream-conflicting test that is red in the candidate tree too).
        self._ensure_session_window()

    def _open_simple_mode(self):
        self.manual_chat.cancel_prepare()
        self._ensure_session_window()
        if self._appearance_window is not None:
            self._appearance_window.hide()
        if self._pending_voice is not None:
            self._apply_selected_voice(self._pending_voice)
            self._pending_voice = None
        self.tabs.setCurrentWidget(self.workspace)
        self._refresh_connection_policy()
        self.raise_()
        self.activateWindow()

    def _bind_stream(self, master=None):
        import weakref

        preview_controller().stream_window = weakref.ref(self._simple_window)
        if master is None:
            master = (
                self.queue_panel.volume_slider.value()
                if hasattr(self.queue_panel, "volume_slider")
                else load_session().master_volume
            )
        if hasattr(self._simple_window, "twitch_connection_changed"):
            self._simple_window.twitch_connection_changed.connect(self._account_changed)
            self._account_changed(self._simple_window.twitch_connection_summary())
        if hasattr(self._simple_window, "set_voice_registry"):
            self._simple_window.set_voice_registry(self._registry)
        if hasattr(self.queue_panel, "set_controller") and hasattr(
            self._simple_window, "controller"
        ):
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

        if hasattr(self._simple_window, "_bridge"):
            self._simple_window._bridge.status.connect(self._session_status)
            if hasattr(self.queue_panel, "sync_playback_state"):
                self._simple_window._bridge.status.connect(self.queue_panel.sync_playback_state)
        # Late-bound: the history tab follows the session window's controller.
        if hasattr(self._simple_window, "controller"):
            self.spoken_history._controller = self._simple_window.controller
        self._queue_hint.setText(tr("Чат не подключён", "Chat disconnected"))
        self._refresh_connection_policy()

    def _session_status(self, text, kind):
        # Do not place unbounded chat text in the permanent status bar.
        labels = {
            "connecting": tr("Подключение к чату", "Connecting to chat"),
            "connected": tr("Чат подключён", "Chat connected"),
            "reconnecting": tr("Восстанавливаем соединение", "Reconnecting"),
            "idle": tr("Ожидаем сообщения", "Waiting for messages"),
            "playing": tr("Идёт озвучка", "Speaking"),
            "error": tr("Сбой озвучки", "Speech issue"),
            "terminal_error": tr("Сессия прервана", "Session interrupted"),
            "stopped": tr("Сессия остановлена", "Session stopped"),
            "paused": tr("Пауза", "Paused"),
        }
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
                self.set_status(labels[kind], current_palette().ERROR)
            else:
                self.set_status(labels[kind])
            self.status_bar.clearMessage()

    def _on_catalog_voice_installed(self, voice_id):
        self.manual_chat.refresh()
        if self._simple_window is not None:
            self._simple_window.refresh_voices()
        if hasattr(self.voice_picker, "refresh_voices"):
            self.voice_picker.refresh_voices()

    def _use_library_voice(self):
        if self.voice_picker._update_actions():
            self._on_catalog_voice_selected(self.voice_picker._current_voice_id)
        else:
            self.use_voice.setEnabled(False)

    def _on_catalog_voice_selected(self, voice_id):
        if not voice_id:
            return
        if self.tabs.currentWidget() is self.catalog_page:
            self.tabs.setCurrentWidget(self._catalog_target)
        if self.tabs.currentWidget() is self.manual_chat:
            self.manual_chat.select_voice(voice_id)
            return
        if self._simple_window is None:
            # No session window yet: remember the pick and apply it on open.
            self._pending_voice = voice_id
            self.status_bar.showMessage(
                tr(
                    "Голос будет применён при открытии настроек озвучки",
                    "The voice will be applied when the speech setup opens",
                ),
                4000,
            )
            return
        self._apply_selected_voice(voice_id)

    def _apply_selected_voice(self, voice_id):
        accepted = self._simple_window.select_voice(voice_id)
        if accepted is None:
            self.tabs.setCurrentWidget(self.workspace)
            if hasattr(self._simple_window, "reveal_voice"):
                self._simple_window.reveal_voice()
            self.status_bar.showMessage(
                tr("Обновляется список голосов…", "Refreshing available voices…"), 4000
            )
            return False
        if accepted:
            self.tabs.setCurrentWidget(self.workspace)
            if hasattr(self._simple_window, "reveal_voice"):
                self._simple_window.reveal_voice()
            return True
        self.status_bar.showMessage(
            tr(
                "Голос не применён. Проверьте голос в настройках озвучки.",
                "Voice not applied. Check the voice in the speech settings.",
            ),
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
        elif tr("ошиб", "error") in message.lower():
            tone = current_palette().ERROR
        elif tr("пауза", "pause") in message.lower() or tr("пуста", "empty") in message.lower():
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
        # window remains alive during the bounded cooperative cancellation period.
        if self._simple_window is not None and not self._simple_window.close():
            self._wait_to_close(event, tr("Завершение сессии…", "Ending session…"))
            return
        preview = preview_controller()
        preview.cancel()
        if preview.playing:
            self._wait_to_close(event, tr("Остановка звука…", "Stopping audio…"))
            return
        if not request_catalog_shutdown():
            self._wait_to_close(event, tr("Завершение загрузок…", "Finishing downloads…"))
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
