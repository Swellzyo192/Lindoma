"""Non-modal appearance settings; commands save and update the live application."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, cast
from PyQt6 import sip
from PyQt6.QtGui import QResizeEvent

if TYPE_CHECKING:
    from lindoma.ui.chat_filter_settings import ChatFilterSettingsPanel
    from lindoma.ui.performance_settings import ChorusSettingsPanel, PerformanceSettingsPanel
    from lindoma.ui.mention_settings import MentionSpeechSettings
    from lindoma.ui.author_settings import AuthorSpeechSettings
    from lindoma.ui.plugin_settings import PluginSettingsPanel
    from lindoma.ui.accent_settings import AccentSettings
    from lindoma.ui.diagnostics_panel import DiagnosticsPanel

from lindoma.ui.window_geometry import fit_initial
from lindoma.ui.i18n import preference, save_preference, tr

from PyQt6.QtCore import QEvent, QPoint, QSize, QSignalBlocker, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFontMetrics, QIcon, QPixmap
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QGridLayout,
                             QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QToolButton, QSizePolicy, QSplitter,
                             QStackedWidget, QVBoxLayout, QWidget)

from lindoma.core.settings_store import SettingsFormatError, SettingsData, read_settings, update_settings
from lindoma.user_paths import current
from lindoma.ui.settings_icons import navigation_icon
from lindoma.ui.settings_tooltip import SidebarTooltip
from lindoma.ui.settings_search import SettingsSearch
from lindoma.ui.settings_search_index import SearchEntry, search
from lindoma.ui.lazy_page import LazyPage
from lindoma.ui.theme import ACCENTS, MODES, Appearance, current_palette, palette_for, theme_manager


class ConnectionsPanel(QGroupBox):
    """Navigation only. Session status and credential state have independent owners."""
    twitch_requested = pyqtSignal()
    login_requested = pyqtSignal()
    code_requested = pyqtSignal()
    youtube_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None=None, *, embedded: bool = False) -> None:
        super().__init__("" if embedded else tr("Подключения", "Connections"), parent)
        from lindoma.ui.safe_text import plain
        outer = QVBoxLayout(self)
        outer.setContentsMargins(2, 2, 2, 2)
        body = QWidget()
        rows = self.rows = QGridLayout(body)
        if embedded:
            self.setObjectName("settingsConnections")
            self.setStyleSheet("QGroupBox#settingsConnections { border: 0; margin: 0; padding: 0; }")
            outer.addWidget(body)
        else:
            self.scroller = QScrollArea()
            self.scroller.setWidgetResizable(True)
            self.scroller.setFrameShape(QScrollArea.Shape.NoFrame)
            self.scroller.setWidget(body)
            outer.addWidget(self.scroller)
        self.account = plain(QLabel(tr("Twitch: вход не проверен", "Twitch: sign-in not checked")))
        self.chat = plain(QLabel(tr("Чат: не подключён", "Chat: disconnected")))
        self.account.setWordWrap(True)
        self.chat.setWordWrap(True)
        self.twitch = QPushButton(tr("Управление аккаунтом", "Manage account"))
        self.login = QPushButton(tr("Войти через Twitch", "Sign in with Twitch"))
        self.login.setProperty("role", "accent")
        self.login.setObjectName("twitch-browser-login")
        self.code = QPushButton(tr("Войти по коду", "Sign in with a code"))
        self.code.setObjectName("twitch-device-login")
        self.login.clicked.connect(lambda: self.login_requested.emit())
        self.code.clicked.connect(lambda: self.code_requested.emit())
        self.twitch.setObjectName("manage-twitch")
        self.twitch.setToolTip(tr("Войти, проверить или сменить учётную запись Twitch", "Sign in, verify or change the Twitch account"))
        self.youtube = QPushButton(tr("Настроить YouTube", "Set up YouTube"))
        self.youtube.setObjectName("manage-youtube")
        self.youtube.setToolTip(tr("Указать ссылку или ID трансляции", "Enter a stream URL or ID"))
        self.twitch.clicked.connect(lambda _checked: self.twitch_requested.emit())
        self.youtube.clicked.connect(lambda _checked: self.youtube_requested.emit())
        yt = QLabel(tr("YouTube: вход не нужен", "YouTube: no sign-in needed"))
        yt.setWordWrap(True)
        self.network_hint = plain(QLabel(tr("Автономный режим: для входа разрешите сеть в разделе «Общие».",
                                           "Offline mode: allow network access in General to sign in.")))
        self.network_hint.setWordWrap(True)
        if embedded:
            for index, widget in enumerate((self.account, self.login, self.code, self.twitch)):
                rows.addWidget(widget, index, 0)
            rows.addWidget(yt, 5, 0)
            rows.addWidget(self.youtube, 6, 0)
            rows.addWidget(self.chat, 7, 0)
            rows.addWidget(self.network_hint, 8, 0)
        else:
            rows.addWidget(self.account, 0, 0)
            rows.addWidget(self.login, 0, 1)
            rows.addWidget(self.code, 1, 1)
            rows.addWidget(self.twitch, 1, 0)
            rows.addWidget(yt, 2, 0)
            rows.addWidget(self.youtube, 2, 1)
            rows.addWidget(self.chat, 3, 0, 1, 2)
            rows.addWidget(self.network_hint, 4, 0, 1, 2)
        rows.setColumnStretch(0, 1)
        self.refresh_policy()

    def refresh_policy(self) -> None:
        from lindoma.core.privacy import offline_enabled
        blocked = offline_enabled()
        self.network_hint.setVisible(blocked)
        for button in (self.login, self.code):
            button.setEnabled(not blocked)
            button.setToolTip(self.network_hint.text() if blocked else "")

    def set_saved(self, saved: bool) -> None:
        if getattr(self,"bound",False):
            return
        self.login.setVisible(not saved)
        self.code.setVisible(not saved)

    def set_account(self, text: str) -> None:
        self.account.setText(tr("Авторизация Twitch: ", "Twitch authorization: ") + text)



class AppearanceDialog(QDialog):
    audio_requested = pyqtSignal()
    connection_policy_changed = pyqtSignal()
    test_limit_saved = pyqtSignal(int)
    catalog_requested = pyqtSignal()
    plugin_changed = pyqtSignal()
    focus_requested = pyqtSignal()
    mixed_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None=None, *, settings_path: Path | None=None) -> None:
        # A native transient of the workspace stays above it on Windows.
        # Keep lifetime ownership without making its window the transient parent.
        super().__init__(None, Qt.WindowType.Window)
        if parent is not None:
            parent.destroyed.connect(self.deleteLater)
            self.setScreen(parent.screen())
        self._settings_path = settings_path
        self.manager = theme_manager()
        self.setWindowTitle(tr('Настройки · Lindoma', 'Settings · Lindoma'))
        fit_initial(self, 900, 700)
        self._keys = ("general", "chat", "voice", "performance", "diagnostics")
        self._titles = titles = (
            tr("Общие", "General"), tr("Чат", "Chat"), tr("Голос и звук", "Voice and sound"),
            tr("Производительность", "Performance"), tr("Диагностика", "Diagnostics"),
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(8)
        self.navigation_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.navigation_splitter.setObjectName("settings-navigation-splitter")
        self.navigation_splitter.setChildrenCollapsible(False)
        self.navigation_splitter.setHandleWidth(5)
        outer.addWidget(self.navigation_splitter, 1)
        self.navigation = QWidget()
        self._nav_path = self._settings_path or current().settings_file
        try:
            choice = read_settings(self._nav_path).get("settings_sidebar")
        except RecursionError:
            choice = None
        saved = cast(SettingsData, choice) if isinstance(choice, dict) else {}
        self._nav_collapsed = saved.get("collapsed") is True
        preferred = saved.get("width")
        self._nav_preferred_width = max(52, min(320, preferred)) if type(preferred) is int else 208
        self._nav_mode = ""
        self._nav_updating = False
        self._nav_layout_timer = QTimer(self)
        self._nav_layout_timer.setSingleShot(True)
        self._nav_layout_timer.timeout.connect(self._layout_navigation)
        self._nav_save_timer = QTimer(self)
        self._nav_save_timer.setSingleShot(True)
        self._nav_save_timer.setInterval(250)
        self._nav_save_timer.timeout.connect(self._persist_navigation)
        nav = QVBoxLayout(self.navigation)
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(4)
        self.nav_toggle = QToolButton()
        self.nav_toggle.setObjectName("settings-nav-toggle")
        self.nav_toggle.setIconSize(QSize(22, 22))
        self.nav_toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.nav_toggle.clicked.connect(self._toggle_navigation)
        nav.addWidget(self.nav_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.nav_buttons: list[QPushButton] = []
        for index, title in enumerate(titles):
            button = QPushButton(title)
            button.setObjectName("settings-nav-" + self._keys[index])
            button.setStyleSheet("QPushButton { text-align: left; }")
            button.setAccessibleName(title)
            button.setToolTip(title)
            button.setIconSize(QSize(22, 22))
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.clicked.connect(lambda _, i=index: self._select(i))
            nav.addWidget(button)
            self.nav_buttons.append(button)
        nav.addStretch()
        self.sidebar_tooltip = SidebarTooltip(self, self.nav_buttons)
        self.navigation.setMinimumWidth(52)
        self.navigation.setMaximumWidth(320)
        self.navigation_splitter.addWidget(self.navigation)
        content_pane = QWidget()
        content_layout = QVBoxLayout(content_pane)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(6)
        self.search = SettingsSearch()
        self.stack = QStackedWidget()
        self.search_stack = QStackedWidget()
        self.search_stack.addWidget(self.stack)
        self.search_stack.addWidget(self.search.results)
        content_layout.addWidget(self.search)
        content_layout.addWidget(self.search_stack, 1)
        self.navigation_splitter.addWidget(content_pane)
        self.navigation_splitter.setStretchFactor(0, 0)
        self.navigation_splitter.setStretchFactor(1, 1)
        self.navigation_splitter.splitterMoved.connect(self._navigation_dragged)
        self._scrolls: dict[str, QScrollArea] = {}
        self._layouts: dict[str, QVBoxLayout] = {}
        self._anchors: dict[str, tuple[str, str, Callable[[], QWidget]]] = {}
        for key, title in zip(self._keys, titles, strict=True):
            scroll = QScrollArea()
            scroll.setObjectName("settings-scroll-" + key)
            scroll.setWidgetResizable(True)
            body = QWidget()
            layout = QVBoxLayout(body)
            layout.setContentsMargins(5, 3, 6, 6)
            layout.setSpacing(12)
            heading = QLabel(title)
            heading.setProperty("role", "title")
            heading.setWordWrap(True)
            layout.addWidget(heading)
            scroll.setWidget(body)
            self.stack.addWidget(scroll)
            self._scrolls[key], self._layouts[key] = scroll, layout

        root = self._card("general", "appearance", tr("Оформление", "Appearance"))
        note = QLabel(tr('Тема и цвет акцента применяются сразу во всех окнах.', 'Theme and accent changes apply immediately to all windows.'))
        note.setWordWrap(True)
        note.setProperty("role", "muted")
        root.addWidget(note)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        root.addLayout(form)
        self.mode = QComboBox()
        self.accent = QComboBox()
        for control, name, label, options in (
                (self.mode, "appearance-mode", tr('&Тема', '&Theme'), MODES),
                (self.accent, "appearance-accent", tr('&Цвет акцента', '&Accent color'), ACCENTS)):
            control.setObjectName(name)
            for key, text in options.items():
                control.addItem(tr(text, {"dark":"Dark", "light":"Light", "mint":"Mint", "blue":"Azure",
                                          "violet":"Violet", "amber":"Amber", "rose":"Rose"}[key]), key)
            form.addRow(label, control)
        self.language_combo = QComboBox()
        self.language_combo.setObjectName("interface-language")
        self.language_combo.addItem(tr("Как в системе", "System default"), "system")
        self.language_combo.addItem("Русский", "ru")
        self.language_combo.addItem("English", "en")
        self.language_combo.setCurrentIndex(self.language_combo.findData(preference()))
        form.addRow(tr("&Язык интерфейса", "Interface &language"), self.language_combo)
        restart = QLabel(tr("Язык изменится при следующем запуске Lindoma.",
                            "The language changes the next time you start Lindoma."))
        restart.setWordWrap(True)
        root.addWidget(restart)
        self.language_combo.currentIndexChanged.connect(self._save_language)
        self.error = QLabel()
        self.error.setProperty("role", "error")
        self.error.setWordWrap(True)
        self.error.hide()
        root.addWidget(self.error)
        self.reset = QPushButton(tr('Сбросить тему и цвет', 'Reset theme and color'))
        self.reset.setObjectName("settings-control-reset")
        self.reset.setToolTip(tr('Ночная тема и мятный акцент', 'Dark theme and mint accent'))
        self.reset.clicked.connect(lambda: self._save(Appearance()))
        root.addWidget(self.reset)
        privacy_card = self._card("general", "privacy", tr("Сеть и приватность", "Network and privacy"))
        from lindoma.core.privacy import policy_options
        privacy, policy_valid = policy_options()
        for key, label in (
            ("offline", tr("Автономный режим", "Offline mode")),
            ("refresh_edge_on_start", tr("Обновлять каталог Edge", "Refresh Edge catalog")),
        ):
            box = QCheckBox(label)
            box.setObjectName(key)
            if key == "refresh_edge_on_start":
                box.setToolTip(tr("Обновление при запуске Lindoma.", "Refresh on Lindoma startup."))
            box.setChecked(privacy.get(key) is True)
            box.setEnabled(policy_valid)
            box.toggled.connect(lambda checked, k=key, b=box: self._save_privacy(k, b, checked))
            privacy_card.addWidget(box)
        network_note = QLabel(tr("Обновление каталога действует при запуске. После изменения сети перезапустите приложение, чтобы закрыть активные соединения.",
                                "Catalog refresh runs at startup. Restart after changing network settings to close active connections."))
        if not policy_valid:
            network_note.setText(tr("Сеть отключена: исправьте или восстановите settings.json и откройте настройки снова.",
                                    "Network disabled: repair or restore settings.json and reopen Settings."))
        network_note.setWordWrap(True)
        privacy_card.addWidget(network_note)
        self.privacy_error = QLabel()
        self.privacy_error.setProperty("role", "error")
        self.privacy_error.setWordWrap(True)
        self.privacy_error.hide()
        privacy_card.addWidget(self.privacy_error)

        self.connections = ConnectionsPanel(embedded=True)
        self._card("chat", "connections", tr("Подключения", "Connections")).addWidget(self.connections)
        self._filters_page = LazyPage(self._build_filters)
        self._layouts["chat"].addWidget(self._filters_page)
        self._anchor("chat", "filters", tr("Ограничения", "Limits"),
                     lambda: self.filters.findChild(QFrame, "chatLimitsCard") or self.filters)
        self._anchor("chat", "words", tr("Слова и ссылки", "Words and links"),
                     lambda: self.filters.findChild(QFrame, "chatWordsAndLinksCard") or self.filters)
        self._chorus_page = LazyPage(self._build_chorus)
        modes = self._card("chat", "chorus", tr("Повторы и фокус", "Repeated messages and focus"))
        modes.addWidget(self._chorus_page)
        focus_heading = QLabel(tr("Обращения ко мне", "Messages addressed to me"))
        focus_heading.setProperty("role", "heading")
        focus_heading.setWordWrap(True)
        modes.addWidget(focus_heading)
        self._anchor("chat", "focus", focus_heading.text(), lambda: focus_heading)
        self._link(modes,
                   tr("Режим фокуса включается в окне трансляции и действует только на новые сообщения.",
                      "Focus mode is controlled in Stream speech and affects only new messages."),
                   tr("Настроить фокус в трансляции", "Configure focus in Stream speech"), self.focus_requested.emit, "focus-settings-link")

        self._accents_page = LazyPage(self._build_accents)
        pronounce = self._card("voice", "pronunciation", tr("Ударения и словарь", "Stress and dictionary"))
        pronounce.addWidget(self._accents_page)
        mixed_heading = QLabel(tr("Английские слова", "English words"))
        mixed_heading.setProperty("role", "heading")
        pronounce.addWidget(mixed_heading)
        self._anchor("voice", "mixed", mixed_heading.text(), lambda: mixed_heading)
        self._link(pronounce,
                   tr("Эксперимент доступен в тестовом чате при выборе Silero v5.6 RU.",
                      "This experiment is available in Test Chat with Silero v5.6 RU."),
                   tr("Открыть тестовый чат", "Open Test Chat"), self.mixed_requested.emit, "mixed-test-chat-link")
        self._mentions_page = LazyPage(self._build_mentions)
        self._authors_page = LazyPage(self._build_authors)
        speech = self._card("voice", "mentions", tr("Обращения и автор", "Mentions and author"))
        speech.addWidget(self._mentions_page)
        speech.addWidget(self._authors_page)
        self._anchor("voice", "authors", tr("Автор сообщений", "Message author"),
                     lambda: self._authors_page.ensure_built())
        self._link_card("voice", "audio", tr("Вывод звука", "Audio output"),
                         tr("Устройство вывода, громкость и проверка находятся в настройке озвучки. Изменение устройства применяется к следующей сессии.",
                            "Output device, volume and playback checks are in Speech setup. Device changes take effect next session."),
                         tr("Настроить вывод звука", "Configure audio output"), self.audio_requested.emit, "configure-audio-output")
        self._plugins_page = LazyPage(self._build_plugins)
        self._card("voice", "effects", tr("Голосовые эффекты", "Voice effects")).addWidget(self._plugins_page)

        self._performance_page = LazyPage(self._build_performance)
        self._layouts["performance"].addWidget(self._performance_page)
        for key, title in (("compute", tr("Вычисления", "Compute")), ("queue", tr("Очередь и задержка", "Queue and latency")),
                           ("silero", tr("Управление Silero", "Silero management"))):
            self._anchor("performance", key, title,
                         lambda key=key: self.performance.findChild(QFrame, "settings-card-" + key) or self.performance)
        self._link_card("performance", "limits-link", tr("Возраст сообщений и пауза", "Message age and cooldown"),
                         tr("Ограничения по времени находятся в настройках чата.", "Time limits are managed in Chat settings."),
                         tr("Перейти к ограничениям чата", "Open Chat limits"), lambda: self.navigate("chat", "filters"), "chat-limits-link")

        self._diagnostics_page = LazyPage(self._build_diagnostics)
        self._layouts["diagnostics"].addWidget(self._diagnostics_page)
        for key, title in (("checks", tr("Проверки", "Checks")), ("report", tr("Отчёт", "Report"))):
            self._anchor("diagnostics", key, title,
                         lambda key=key: self.diagnostics.findChild(QFrame, "settings-card-" + key) or self.diagnostics)
        about_layout = self._card("diagnostics", "about", tr("О сборке", "About build"))
        from lindoma.core.build_identity import portable_build_id
        from lindoma import __version__
        identity = portable_build_id()
        build = QLineEdit(identity or "Lindoma " + __version__ + " · " + tr("ID сборки недоступен", "Build ID unavailable"))
        build.setObjectName("portable-build-id")
        build.setAccessibleName(tr("Версия и ID сборки", "Version and build ID"))
        build.setReadOnly(True)
        about_layout.addWidget(QLabel(tr("Версия и идентификатор исходников", "Version and source ID")))
        about_layout.addWidget(build)
        copy = QPushButton(tr("Копировать ID сборки", "Copy build ID"))
        copy.setObjectName("copy-build-id")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(build.text()))
        about_layout.addWidget(copy)
        self._lazy = {
            "general": (),
            "chat": (self._filters_page, self._chorus_page),
            "voice": (self._accents_page, self._mentions_page, self._authors_page, self._plugins_page),
            "performance": (self._performance_page,),
            "diagnostics": (self._diagnostics_page,),
        }
        for layout in self._layouts.values():
            layout.addStretch()
        self.nav_error = QLabel()
        self.nav_error.setProperty("role", "error")
        self.nav_error.setWordWrap(True)
        self.nav_error.hide()
        outer.addWidget(self.nav_error)
        footer = QHBoxLayout()
        footer.addStretch()
        close = QPushButton(tr('Закрыть', 'Close'))
        close.setObjectName("settings-close")
        close.setToolTip(tr("Несохранённые правки остаются в настройках до выхода из приложения.",
                            "Unsaved edits remain in Settings until the application closes."))
        close.setAutoDefault(False)
        close.clicked.connect(self.close)
        footer.addWidget(close)
        outer.addLayout(footer)
        self.search.query_changed.connect(self._search_changed)
        self.search.chosen.connect(self._search_chosen)
        self._select(0)
        self.manager.changed.connect(self.sync)
        self.manager.changed.connect(self._set_navigation_icons)
        self.manager.changed.connect(self.search.refresh_icon)
        self._set_navigation_icons()
        self.sync()
        self._layout_navigation()
        self.mode.currentIndexChanged.connect(self._edited)
        self.accent.currentIndexChanged.connect(self._edited)

    def _card(self, category: str, key: str, title: str) -> QVBoxLayout:
        card = QFrame()
        card.setProperty("role", "card")
        card.setObjectName("settings-card-" + key)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)
        heading = QLabel(title)
        heading.setProperty("role", "heading")
        heading.setWordWrap(True)
        layout.addWidget(heading)
        self._anchor(category, key, title, lambda: heading)
        self._layouts[category].addWidget(card)
        return layout

    def _anchor(self, category: str, key: str, title: str, target: Callable[[], QWidget]) -> None:
        self._anchors[key] = category, title, target

    @staticmethod
    def _link(layout: QVBoxLayout, note: str, label: str, action: Callable[[], None], name: str = "") -> None:
        detail = QLabel(note)
        detail.setWordWrap(True)
        layout.addWidget(detail)
        button = QPushButton(label)
        if name:
            button.setObjectName(name)
        button.clicked.connect(action)
        layout.addWidget(button)

    def _link_card(self, category: str, key: str, title: str, note: str, label: str,
                   action: Callable[[], None], name: str = "") -> None:
        self._link(self._card(category, key, title), note, label, action, name)

    @property
    def category(self) -> str:
        return self._keys[self.stack.currentIndex()]

    @property
    def active_scroll(self) -> QScrollArea:
        return self._scrolls[self.category]

    def navigate(self, category: str, card: str | None = None) -> None:
        self._select(self._keys.index(category))
        self.nav_buttons[self.stack.currentIndex()].setFocus(Qt.FocusReason.OtherFocusReason)
        if card is not None and self._anchors[card][0] == category:
            self._reveal(self._anchors[card][2](), focus=False)

    def _select(self, index: int) -> None:
        if not 0 <= index < len(self._keys):
            return
        self.sidebar_tooltip.cancel()
        if self.search.field.text():
            self.search.clear()
        self.search_stack.setCurrentWidget(self.stack)
        key = self._keys[index]
        for page in self._lazy[key]:
            page.ensure_built()
        self.stack.setCurrentIndex(index)
        self.nav_buttons[index].setChecked(True)
        self._layout_navigation()

    def _reveal(self, widget: QWidget, *, focus: bool) -> None:
        scroll = self.active_scroll
        def reveal() -> None:
            if not sip.isdeleted(self) and not sip.isdeleted(widget) and self.active_scroll is scroll and widget.isVisible():
                y = widget.mapTo(scroll.widget(), QPoint(0, 0)).y()
                scroll.verticalScrollBar().setValue(max(0, y - 8))
                if focus:
                    widget.setFocus(Qt.FocusReason.OtherFocusReason)
                    scroll.ensureWidgetVisible(widget, 0, 8)
        reveal()
        QTimer.singleShot(0, reveal)

    def _search_changed(self, query: str) -> None:
        self.sidebar_tooltip.cancel()
        if query.strip():
            self.search.show_results(tuple(entry for entry in search(query) if self._search_available(entry)))
            self.search_stack.setCurrentWidget(self.search.results)
        else:
            self.search_stack.setCurrentWidget(self.stack)

    def _search_available(self, entry: SearchEntry) -> bool:
        # Transient actions do not exist until the owning operation does.
        transient = {
            "reload-filters": (self._filters_page, "filterPolicyReload"),
            "stress-cancel": (self._accents_page, "settings-control-accents-cancel_install"),
            "cuda-cancel": (self._performance_page, "settings-control-performance-accelerator_cancel"),
            "cancel-check": (self._diagnostics_page, "settings-control-diagnostics-cancel_check"),
        }
        if entry.key not in transient:
            return True
        page, name = transient[entry.key]
        pane = page.content
        widget = pane.findChild(QWidget, name) if pane is not None else None
        return widget is not None and not widget.isHidden()

    @staticmethod
    def _name_controls(controls: dict[str, QWidget]) -> None:
        for key, widget in controls.items():
            widget.setObjectName("settings-control-" + key.replace(".", "-"))

    def _search_chosen(self, entry: object) -> None:
        if not isinstance(entry, SearchEntry) or entry.card not in self._anchors:
            return
        category, _, anchor = self._anchors[entry.card]
        if category != entry.category:
            return
        self.search.clear()
        self.navigate(category)
        target = entry.target
        if target.startswith("@plugins.") and target not in ("@plugins.details", "@plugins.disable"):
            self.plugins.details.setChecked(True)
        name = "settings-control-" + target[1:].replace(".", "-") if target.startswith("@") else target
        widget = self.active_scroll.widget().findChild(QWidget, name) if name else None
        if widget is None or not widget.isVisible():
            fallbacks = {
                "mentionSpeechPrefix": "mentionSpeechMode",
                "configure_twitch": "twitch-browser-login",
                "twitch_device_login": "twitch-device-login",
                "settings-control-filters-save": "filterPolicyReload",
                "settings-control-accents-check_component": "settings-control-accents-mode",
                "settings-control-accents-cancel_install": "settings-control-accents-mode",
                "settings-control-performance-accelerator_cancel": "performance-probe",
                "settings-control-diagnostics-cancel_check": "settings-control-diagnostics-check_button",
            }
            fallback = fallbacks.get(name)
            widget = self.active_scroll.widget().findChild(QWidget, fallback) if fallback else None
        if widget is None or not widget.isVisible():
            widget = anchor()
        self._reveal(widget, focus=widget.isEnabled() and widget.focusPolicy() != Qt.FocusPolicy.NoFocus)

    def _build_chorus(self) -> ChorusSettingsPanel:
        from lindoma.ui.performance_settings import ChorusSettingsPanel
        pane = ChorusSettingsPanel(settings_path=self._settings_path)
        self._name_controls({"chorus.save": pane.save})
        return pane

    def _build_mentions(self) -> MentionSpeechSettings:
        from lindoma.ui.mention_settings import MentionSpeechSettings
        return MentionSpeechSettings(settings_path=self._settings_path)

    def _build_authors(self) -> AuthorSpeechSettings:
        from lindoma.ui.author_settings import AuthorSpeechSettings
        pane = AuthorSpeechSettings(settings_path=self._settings_path)
        self._name_controls({"authors.mode": pane.mode, "authors.save": pane.save})
        return pane

    def _build_filters(self) -> ChatFilterSettingsPanel:
        from lindoma.ui.chat_filter_settings import ChatFilterSettingsPanel
        pane = ChatFilterSettingsPanel(settings_path=self._settings_path, embedded=True)
        pane.test_limit_saved.connect(self.test_limit_saved)
        def identify_save() -> None:
            button = getattr(pane, "save", None)
            if isinstance(button, QPushButton):
                self._name_controls({"filters.save": button})
        identify_save()
        pane.reloaded.connect(identify_save)
        return pane

    def _build_performance(self) -> PerformanceSettingsPanel:
        from lindoma.ui.performance_settings import PerformanceSettingsPanel
        pane = PerformanceSettingsPanel(embedded=True)
        self._name_controls({
            "performance.depth": pane.depth, "performance.gap": pane.gap,
            "performance.prewarm": pane.flags["prewarm"], "performance.retain": pane.flags["retain"],
            "performance.recover": pane.flags["recover"], "performance.save_stream": pane.save_stream,
            "performance.accelerator_cancel": pane.accelerator_cancel, "performance.restart": pane.restart,
            "performance.unload": pane.unload,
        })
        return pane

    def _build_plugins(self) -> PluginSettingsPanel:
        from lindoma.ui.plugin_settings import PluginSettingsPanel
        pane = PluginSettingsPanel(embedded=True)
        pane.settings_changed.connect(self.plugin_changed)
        self._name_controls({
            "plugins.details": pane.details, "plugins.enabled": pane.enabled, "plugins.live": pane.live,
            "plugins.fallback": pane.fallback, "plugins.host": pane.host, "plugins.port": pane.port,
            "plugins.model": pane.model, "plugins.apply": pane.apply, "plugins.disable": pane.disable,
        })
        return pane

    def _build_accents(self) -> AccentSettings:
        from lindoma.ui.accent_settings import AccentSettings
        pane = AccentSettings(settings_path=self._settings_path, embedded=True)
        pane.catalog_requested.connect(self.catalog_requested)
        self._name_controls({
            "accents.profile": pane.profile, "accents.mode": pane.mode, "accents.apply": pane.apply,
            "accents.install": pane.install, "accents.check_component": pane.check_component,
            "accents.cancel_install": pane.cancel_install, "accents.words": pane.words,
        })
        return pane

    def _build_diagnostics(self) -> DiagnosticsPanel:
        from lindoma.ui.diagnostics_panel import DiagnosticsPanel
        pane = DiagnosticsPanel(embedded=True)
        self._name_controls({"diagnostics.check_button": pane.check_button,
                             "diagnostics.cancel_check": pane.cancel_check,
                             "diagnostics.export": pane.export})
        return pane

    @property
    def filters(self) -> ChatFilterSettingsPanel:
        return self._filters_page.ensure_built()

    @property
    def performance(self) -> PerformanceSettingsPanel:
        return self._performance_page.ensure_built()

    @property
    def plugins(self) -> PluginSettingsPanel:
        return self._plugins_page.ensure_built()

    @property
    def accents(self) -> AccentSettings:
        return self._accents_page.ensure_built()

    @property
    def diagnostics(self) -> DiagnosticsPanel:
        return self._diagnostics_page.ensure_built()

    def reload_plugins_if_built(self) -> None:
        if self._plugins_page.content is not None:
            self._plugins_page.content.reload()

    def done(self, result: int) -> None:
        self.sidebar_tooltip.cancel()
        if self._nav_save_timer.isActive():
            self._nav_save_timer.stop()
            self._persist_navigation()
        for prompt in self.findChildren(QDialog):
            if prompt.isVisible():
                prompt.reject()
        super().done(result)

    def _set_navigation_icons(self) -> None:
        color = current_palette().FG_PRIMARY
        dpr = self.devicePixelRatioF()
        for key, button in zip(self._keys, self.nav_buttons, strict=True):
            button.setIcon(navigation_icon(key, color, dpr))
        self.nav_toggle.setIcon(navigation_icon("menu", color, dpr))
        self._layout_navigation()

    def _navigation_bounds(self) -> tuple[int, int, int, int]:
        compact = max(52, self.nav_toggle.sizeHint().width() + 4)
        expanded = max(164, max(QFontMetrics(button.font()).horizontalAdvance(title)
                                for button, title in zip(self.nav_buttons, self._titles, strict=True)) + 58)
        total = max(0, self.contentsRect().width() - 16 - self.navigation_splitter.handleWidth())
        # Reserve enough real content area for a compact settings form.
        content_min = max(408, max(scroll.widget().minimumSizeHint().width() for scroll in self._scrolls.values()) + 18)
        maximum = max(compact, min(320, total - content_min))
        return compact, expanded, maximum, total

    def _set_navigation_presentation(self, compact: bool) -> None:
        mode = "compact" if compact else "expanded"
        self.sidebar_tooltip.set_compact(compact)
        if mode != self._nav_mode:
            self._nav_mode = mode
            for button, title in zip(self.nav_buttons, self._titles, strict=True):
                button.setText("" if compact else title)
                button.setStyleSheet("QPushButton { text-align: left; }")
        label = tr("Развернуть боковую панель", "Expand sidebar") if compact else tr("Свернуть боковую панель", "Collapse sidebar")
        self.nav_toggle.setAccessibleName(label)
        self.nav_toggle.setToolTip(label)

    def _layout_navigation(self) -> None:
        if not hasattr(self, "nav_error") or self._nav_updating:
            return
        self._nav_updating = True
        try:
            compact, expanded, maximum, total = self._navigation_bounds()
            collapse = self._nav_collapsed or maximum < expanded
            width = compact if collapse else min(maximum, max(expanded, self._nav_preferred_width))
            self._set_navigation_presentation(collapse)
            self.navigation.setMinimumWidth(compact)
            self.navigation.setMaximumWidth(maximum)
            if self.nav_toggle.width() != compact:
                self.nav_toggle.setFixedWidth(compact)
            self.navigation_splitter.setSizes([width, max(0, total - width)])
        finally:
            self._nav_updating = False

    def _navigation_dragged(self, pos: int, index: int) -> None:
        if self._nav_updating or index != 1:
            return
        self.sidebar_tooltip.cancel()
        compact, expanded, maximum, _ = self._navigation_bounds()
        width = min(maximum, max(compact, pos))
        if width < expanded:
            self._nav_collapsed = True
        else:
            self._nav_collapsed = False
            self._nav_preferred_width = width
        self._layout_navigation()
        self._nav_save_timer.start()

    def _toggle_navigation(self) -> None:
        self._nav_collapsed = self._nav_mode == "expanded"
        self._layout_navigation()
        self._nav_save_timer.stop()
        self._persist_navigation()

    def _persist_navigation(self) -> None:
        try:
            def write(data: SettingsData) -> None:
                data["settings_sidebar"] = {"collapsed": self._nav_collapsed, "width": self._nav_preferred_width}
            update_settings(self._nav_path, write)
        except (OSError, ValueError, TimeoutError):
            self.nav_error.setText(tr("Не удалось сохранить ширину панели.", "Could not save the sidebar width."))
            self.nav_error.show()
        else:
            self.nav_error.hide()

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        self._layout_navigation()
        if hasattr(self, "_nav_layout_timer"):
            self._nav_layout_timer.start(0)

    def changeEvent(self, event: QEvent | None) -> None:
        super().changeEvent(event)
        if event is not None and event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(self, "_nav_layout_timer"):
            self._nav_layout_timer.start(0)

    def _save_privacy(self, key: str, box: QCheckBox, checked: bool) -> None:
        from lindoma.core.privacy import save_option
        try:
            save_option(key, checked)
        except (OSError, SettingsFormatError):
            with QSignalBlocker(box):
                box.setChecked(not checked)
            self.privacy_error.setText(tr("Не удалось сохранить настройки сети.", "Could not save network settings."))
            self.privacy_error.show()
        else:
            self.privacy_error.hide()
            self.connection_policy_changed.emit()

    def _save_language(self) -> None:
        try:
            save_preference(self.language_combo.currentData())
        except OSError:
            with QSignalBlocker(self.language_combo):
                self.language_combo.setCurrentIndex(self.language_combo.findData(preference()))
            self.error.setText(tr("Не удалось сохранить язык. Проверьте файл настроек и права на запись.",
                                  "Could not save the language. Check the settings file and write permissions."))
            self.error.show()
        else:
            self.error.hide()

    def sync(self) -> None:
        choice = self.manager.active
        with QSignalBlocker(self.mode), QSignalBlocker(self.accent):
            self.mode.setCurrentIndex(self.mode.findData(choice.mode))
            self.accent.setCurrentIndex(self.accent.findData(choice.accent))
            for i, key in enumerate(ACCENTS):
                swatch = QPixmap(16, 16)
                swatch.fill(QColor(palette_for(Appearance(choice.mode, key)).ACCENT))
                self.accent.setItemIcon(i, QIcon(swatch))
        self.reset.setEnabled(choice != Appearance())

    def _edited(self) -> None:
        self._save(Appearance(self.mode.currentData(), self.accent.currentData()))

    def _save(self, choice: Appearance) -> None:
        try:
            self.manager.save(choice)
        except SettingsFormatError:
            self.sync()
            self.error.setText(tr('Файл настроек повреждён и не изменён. Сохраните его копию и восстановите корректный JSON.', 'The settings file is damaged and was not changed. Back it up and restore valid JSON.'))
            self.error.show()
        except TimeoutError:
            self.sync()
            self.error.setText(tr('Файл настроек занят. Повторите изменение через несколько секунд.', 'The settings file is busy. Try again in a few seconds.'))
            self.error.show()
        except OSError:
            self.sync()
            self.error.setText(tr('Не удалось сохранить оформление. Проверьте права на папку настроек.', 'Could not save appearance. Check settings folder permissions.'))
            self.error.show()
        else:
            self.error.hide()
