"""Non-modal appearance settings; commands save and update the live application."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from PyQt6.QtGui import QResizeEvent

if TYPE_CHECKING:
    from lindoma.ui.chat_filter_settings import ChatFilterSettingsPanel
    from lindoma.ui.performance_settings import PerformanceSettingsPanel
    from lindoma.ui.plugin_settings import PluginSettingsPanel
    from lindoma.ui.accent_settings import AccentSettings
    from lindoma.ui.diagnostics_panel import DiagnosticsPanel

from lindoma.ui.window_geometry import fit_initial
from lindoma.ui.i18n import preference, save_preference, tr

from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtWidgets import QCheckBox, QComboBox, QDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget

from lindoma.core.settings_store import SettingsFormatError
from lindoma.ui.lazy_page import LazyTabs
from lindoma.ui.theme import ACCENTS, MODES, Appearance, palette_for, theme_manager


class ConnectionsPanel(QGroupBox):
    """Navigation only. Session status and credential state have independent owners."""
    twitch_requested = pyqtSignal()
    login_requested = pyqtSignal()
    code_requested = pyqtSignal()
    youtube_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None=None) -> None:
        super().__init__(tr("Подключения", "Connections"), parent)
        from lindoma.ui.safe_text import plain
        outer = QVBoxLayout(self)
        outer.setContentsMargins(2, 2, 2, 2)
        self.scroller = QScrollArea()
        self.scroller.setWidgetResizable(True)
        self.scroller.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        rows = self.rows = QGridLayout(body)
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
        rows.addWidget(self.account, 0, 0)
        rows.addWidget(self.login, 0, 1)
        rows.addWidget(self.code, 1, 1)
        rows.addWidget(self.twitch, 1, 0)
        yt = QLabel(tr("YouTube: вход не нужен", "YouTube: no sign-in needed"))
        yt.setWordWrap(True)
        rows.addWidget(yt, 2, 0)
        rows.addWidget(self.youtube, 2, 1)
        rows.addWidget(self.chat, 3, 0, 1, 2)
        rows.setColumnStretch(0, 1)
        self.network_hint = plain(QLabel(tr("Автономный режим: для входа разрешите сеть в настройках оформления.",
                                           "Offline mode: allow network access in Appearance to sign in.")))
        self.network_hint.setWordWrap(True)
        rows.addWidget(self.network_hint, 4, 0, 1, 2)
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
        fit_initial(self, 760, 700)
        outer = QVBoxLayout(self)
        self.tabs = tabs = LazyTabs()
        # A horizontal strip of nine translated tab names hides destinations even
        # on ordinary desktop windows. A single keyboard-accessible selector
        # lists every page without panning; preserve tabs as the deep-link API.
        sections = QFormLayout()
        self.section_picker = QComboBox()
        self.section_picker.setObjectName("settings-section")
        self.section_picker.setAccessibleName(tr("Раздел настроек", "Settings section"))
        sections.addRow(tr("&Раздел", "&Section"), self.section_picker)
        self.section_label = sections.labelForField(self.section_picker)
        outer.addLayout(sections)
        nav = QGridLayout()
        nav.setSpacing(4)
        outer.addLayout(nav)
        tabs.tabBar().hide()
        outer.addWidget(tabs)
        general = QWidget()
        tabs.setUsesScrollButtons(True)
        general_scroll = QScrollArea()
        general_scroll.setWidgetResizable(True)
        general_scroll.setWidget(general)
        tabs.addTab(general_scroll, tr("Оформление", "Appearance"))
        self.connections = ConnectionsPanel()
        tabs.addTab(self.connections, tr("Подключения", "Connections"))
        self._filters_page = tabs.add_lazy(self._build_filters, tr("Фильтры чата", "Chat filters"))
        audio = QWidget()
        audio_layout = QVBoxLayout(audio)
        help_text = QLabel(tr("Устройство вывода, громкость и проверка воспроизведения находятся в настройке озвучки. Изменение устройства применяется к следующему запуску сессии.",
                              "Output device and playback volume are in Speech setup. Device changes take effect for the next session."))
        help_text.setWordWrap(True)
        audio_layout.addWidget(help_text)
        output = QPushButton(tr("Настроить вывод звука", "Configure audio output"))
        output.setObjectName("configure-audio-output")
        output.clicked.connect(lambda _checked: self.audio_requested.emit())
        audio_layout.addWidget(output)
        audio_layout.addStretch()
        tabs.addTab(audio, tr("Звук", "Audio"))
        self._performance_page = tabs.add_lazy(self._build_performance, tr("Производительность", "Performance"))
        self._plugins_page = tabs.add_lazy(self._build_plugins, tr("Плагины", "Plugins"))
        self._accents_page = tabs.add_lazy(self._build_accents, tr("Ударения", "Stress"))
        self._diagnostics_page = tabs.add_lazy(self._build_diagnostics, tr("Диагностика", "Diagnostics"))
        about = QWidget()
        about_layout = QVBoxLayout(about)
        from lindoma.core.build_identity import portable_build_id
        from lindoma import __version__
        identity = portable_build_id()
        build = QLineEdit(identity or "Lindoma " + __version__ + " · " + tr("ID сборки недоступен", "Build ID unavailable"))
        build.setObjectName("portable-build-id")
        build.setAccessibleName(tr("Версия и ID сборки", "Version and build ID"))
        build.setReadOnly(True)
        about_layout.addWidget(QLabel(tr("Версия и идентификатор исходников", "Version and source ID")))
        about_layout.addWidget(build)
        about_layout.addStretch()
        tabs.addTab(about, tr("О сборке", "About build"))
        for i in range(tabs.count()):
            self.section_picker.addItem(tabs.tabText(i))
        self.nav_buttons = []
        for i in range(tabs.count()):
            button = QPushButton(tabs.tabText(i))
            # Until the first resize selects a navigation mode, retain only the
            # compact selector in the minimum size hint (not both navigation UIs).
            button.hide()
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.clicked.connect(lambda _, index=i: tabs.setCurrentIndex(index))
            nav.addWidget(button, i // 3, i % 3)
            self.nav_buttons.append(button)
        self.nav_buttons[0].setChecked(True)
        tabs.currentChanged.connect(lambda i: self.nav_buttons[i].setChecked(True))
        self.section_picker.setMaxVisibleItems(tabs.count())
        self.section_picker.currentIndexChanged.connect(tabs.setCurrentIndex)
        tabs.currentChanged.connect(self.section_picker.setCurrentIndex)
        root = QVBoxLayout(general)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(12)
        title = QLabel(tr('Оформление', 'Appearance'))
        title.setProperty("role", "title")
        root.addWidget(title)
        note = QLabel(tr('Тема и цвет акцента применяются сразу во всех окнах.', 'Theme and accent changes apply immediately to all windows.'))
        note.setWordWrap(True)
        note.setProperty("role", "muted")
        root.addWidget(note)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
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
        from lindoma.core.privacy import policy_options
        privacy, policy_valid = policy_options()
        for key, label in (
            ("offline", tr("Автономный режим", "Offline mode")),
            ("refresh_edge_on_start", tr("Обновлять каталог Edge при запуске", "Refresh Edge catalog at startup")),
        ):
            box = QCheckBox(label)
            box.setObjectName(key)
            box.setChecked(privacy.get(key) is True)
            box.setEnabled(policy_valid)
            box.toggled.connect(lambda checked, k=key, b=box: self._save_privacy(k, b, checked))
            form.addRow(box)
        root.addLayout(form)
        network_note = QLabel(tr("После изменения сети перезапустите приложение, чтобы закрыть активные соединения.",
                                "Restart after changing network settings to close active connections."))
        if not policy_valid:
            network_note.setText(tr("Сеть отключена: исправьте или восстановите settings.json и откройте настройки снова.",
                                    "Network disabled: repair or restore settings.json and reopen Settings."))
        network_note.setWordWrap(True)
        root.addWidget(network_note)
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
        root.addStretch()
        buttons = QHBoxLayout()
        self.reset = QPushButton(tr('Сбросить тему и цвет', 'Reset theme and color'))
        self.reset.setToolTip(tr('Ночная тема и мятный акцент', 'Dark theme and mint accent'))
        self.reset.clicked.connect(lambda: self._save(Appearance()))
        buttons.addWidget(self.reset)
        buttons.addStretch()
        close = QPushButton(tr('Закрыть', 'Close'))
        close.setAutoDefault(False)
        close.clicked.connect(self.close)
        root.addLayout(buttons)
        outer.addWidget(close)
        self.manager.changed.connect(self.sync)
        self.sync()
        self.mode.currentIndexChanged.connect(self._edited)
        self.accent.currentIndexChanged.connect(self._edited)

    def _build_filters(self) -> ChatFilterSettingsPanel:
        from lindoma.ui.chat_filter_settings import ChatFilterSettingsPanel
        pane = ChatFilterSettingsPanel(settings_path=self._settings_path)
        pane.test_limit_saved.connect(self.test_limit_saved)
        return pane

    def _build_performance(self) -> PerformanceSettingsPanel:
        from lindoma.ui.performance_settings import PerformanceSettingsPanel
        return PerformanceSettingsPanel()

    def _build_plugins(self) -> PluginSettingsPanel:
        from lindoma.ui.plugin_settings import PluginSettingsPanel
        pane = PluginSettingsPanel()
        pane.settings_changed.connect(self.plugin_changed)
        return pane

    def _build_accents(self) -> AccentSettings:
        from lindoma.ui.accent_settings import AccentSettings
        pane = AccentSettings(settings_path=self._settings_path)
        pane.catalog_requested.connect(self.catalog_requested)
        return pane

    def _build_diagnostics(self) -> DiagnosticsPanel:
        from lindoma.ui.diagnostics_panel import DiagnosticsPanel
        return DiagnosticsPanel()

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
        for prompt in self.findChildren(QDialog):
            if prompt.isVisible():
                prompt.reject()
        super().done(result)

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        small = self.width() < 560 or self.height() < 480
        self.section_picker.setVisible(small)
        self.section_label.setVisible(small)
        for button in self.nav_buttons:
            button.setVisible(not small)

    def _save_privacy(self, key: str, box: QCheckBox, checked: bool) -> None:
        from lindoma.core.privacy import save_option
        try:
            save_option(key, checked)
        except (OSError, SettingsFormatError):
            with QSignalBlocker(box):
                box.setChecked(not checked)
            self.error.setText(tr("Не удалось сохранить настройки сети.", "Could not save network settings."))
            self.error.show()
        else:
            self.error.hide()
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
