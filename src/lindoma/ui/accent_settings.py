"""Per-engine Russian stress settings. Loading the page never installs components."""
import threading
from pathlib import Path
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (QComboBox, QFormLayout, QLabel, QMessageBox, QPlainTextEdit,
                             QPushButton, QScrollArea, QScrollBar, QWidget, QVBoxLayout)
from lindoma.tts import accent_config as config
from lindoma.ui.i18n import tr
from lindoma.ui.settings_prompt import settings_confirmation

LABELS = {
    "auto": ("Автоматически", "Automatic"), "ruaccent": ("RUAccent · пословный", "RUAccent · word-level"),
    "silero_stress": ("Silero Stress", "Silero Stress"), "espeak": ("eSpeak (совместимость)", "eSpeak (compatibility)"),
    "manual": ("Только ручная разметка", "Manual marks only"), "dictionary": ("Словарь и ручная разметка", "Dictionary and manual marks"),
}


_DICTIONARY_PROBLEMS = {
    "length": ("Словарь слишком длинный.", "The dictionary is too long."),
    "limit": ("Не больше {limit} записей.", "Use at most {limit} entries."),
    "format": ("Нужен формат «слово = разметка».", "Use word = marked word."),
    "word": ("Слева нужно одно русское слово до 64 букв.", "Use one Russian word of up to 64 letters on the left."),
    "mark": ("Поставьте один знак ударения над гласной или «+» перед ней.",
             "Use one acute accent on the vowel or a plus sign before it."),
    "mismatch": ("Слева и справа должно быть одно и то же слово.", "Both sides must be the same word."),
    "duplicate": ("Это слово уже есть выше.", "This word is already listed above."),
}


class DictionaryLineError(ValueError):
    def __init__(self, reason: str, line: int | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.line = line


def parse_dictionary(text: str) -> dict[str, str]:
    if len(text) > 65536:
        raise DictionaryLineError("length")
    pairs: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        if line.count("=") != 1:
            raise DictionaryLineError("format", number)
        key, value = line.split("=")
        try:
            entry = config.validate_dictionary({key: value})
        except config.DictionaryEntryError as exc:
            raise DictionaryLineError(str(exc), number) from exc
        if next(iter(entry)) in pairs:
            raise DictionaryLineError("duplicate", number)
        if len(pairs) == config.MAX_DICTIONARY_ENTRIES:
            raise DictionaryLineError("limit", number)
        pairs.update(entry)
    return pairs


class AccentSettings(QWidget):
    catalog_requested = pyqtSignal()
    checked = pyqtSignal(int, bool)
    installed = pyqtSignal(bool)

    def __init__(self, parent: QWidget | None=None, *, settings_path: Path | None=None, embedded: bool=False) -> None:
        super().__init__(parent)
        self._embedded = embedded
        self._initializing = embedded
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        if embedded:
            box = outer
        else:
            body = QWidget()
            self.scroll = QScrollArea()
            self.scroll.setWidgetResizable(True)
            self.scroll.setWidget(body)
            outer.addWidget(self.scroll)
            box = QVBoxLayout(body)
        self._epoch = 0
        self._busy = False
        self._ruaccent_confirmation: QMessageBox | None = None
        self._cancel = threading.Event()
        self.destroyed.connect(lambda _, event=self._cancel: event.set())
        self.checked.connect(self._checked)
        self.installed.connect(self._installed)
        self.profile, self.mode = QComboBox(), QComboBox()
        self.profile.addItem("Silero CIS Base · RU", "silero_cis")
        self.profile.addItem("Kokoro RU", "kokoro_ru")
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        for caption, field in ((tr("Движок", "Engine"), self.profile),
                               (tr("Расстановка ударений", "Stress frontend"), self.mode)):
            label = QLabel(caption)
            label.setWordWrap(True)
            label.setBuddy(field)
            form.addRow(label, field)
        box.addLayout(form)
        note = QLabel(tr("Обычный Silero v5.6 использует собственные ударения. Явная разметка имеет приоритет. Если выбранный компонент недоступен, подмена не выполняется.",
                         "Standard Silero v5.6 uses its own stress handling. Explicit marks take priority. Unavailable frontends are not silently replaced."))
        note.setWordWrap(True)
        box.addWidget(note)
        self.state = QLabel()
        self.state.setWordWrap(True)
        box.addWidget(self.state)
        self.check_component = QPushButton(tr("Проверить RUAccent", "Check RUAccent"))
        self.check_component.clicked.connect(self._mode)
        self.check_component.hide()
        box.addWidget(self.check_component)
        self.apply = QPushButton(tr("Сохранить режим", "Save mode"))
        self.apply.clicked.connect(self._save)
        box.addWidget(self.apply)
        self.install = QPushButton(tr("Установить / восстановить компонент", "Install / repair component"))
        self.install.clicked.connect(self._install)
        box.addWidget(self.install)
        self.cancel_install = QPushButton(tr("Отменить установку RUAccent", "Cancel RUAccent installation"))
        self.cancel_install.clicked.connect(self._cancel_install)
        self.cancel_install.hide()
        box.addWidget(self.cancel_install)
        self.words = QPlainTextEdit()
        self.words.setAccessibleName(tr("Словарь ударений", "Stress dictionary"))
        self.words.setPlaceholderText("молоко=молок+о")
        instructions = QLabel(tr("Общий словарь: слово=разметка, по одному на строку", "Shared dictionary: word=marked word, one entry per line"))
        instructions.setWordWrap(True)
        box.addWidget(instructions)
        box.addWidget(self.words)
        self._saved_words: dict[str, str] = {}
        try:
            self._saved_words = config.get_dictionary(strict=True)
            self.words.setPlainText("\n".join(f"{k}={v}" for k, v in self._saved_words.items()))
        except (ValueError, OSError):
            self.words.setReadOnly(True)
        save = self.save_dictionary = QPushButton(tr("Сохранить словарь", "Save dictionary"))
        save.setObjectName("stress-dictionary-save")
        save.setEnabled(not self.words.isReadOnly())
        save.clicked.connect(self._save_words)
        box.addWidget(save)
        self.status = QLabel()
        self.status.setWordWrap(True)
        if self.words.isReadOnly():
            self.status.setText(tr("Не удалось открыть словарь. Существующие записи не будут заменены.",
                                   "Could not open the dictionary. Existing entries will not be overwritten."))
        box.addWidget(self.status)
        if not embedded:
            from lindoma.ui.mention_settings import MentionSpeechSettings
            self.mentions = MentionSpeechSettings(settings_path=settings_path)
            box.addWidget(self.mentions)
            from lindoma.ui.author_settings import AuthorSpeechSettings
            self.authors = AuthorSpeechSettings(settings_path=settings_path)
            box.addWidget(self.authors)
        self.profile.currentIndexChanged.connect(self._profile)
        self.mode.currentIndexChanged.connect(self._mode)
        self._profile()
        self._initializing = False

    def horizontalScrollBar(self) -> QScrollBar:
        return self.scroll.horizontalScrollBar()

    def verticalScrollBar(self) -> QScrollBar:
        return self.scroll.verticalScrollBar()

    def _profile(self) -> None:
        profile = self.profile.currentData()
        self.mode.blockSignals(True)
        try:
            self.mode.clear()
            for mode in config.allowed_modes(profile):
                self.mode.addItem(tr(*LABELS[mode]), mode)
            self.mode.setCurrentIndex(self.mode.findData(config.get_mode(profile)))
        finally:
            self.mode.blockSignals(False)
        self._mode()

    def _effective(self) -> str:
        mode = self.mode.currentData()
        if mode == "auto":
            return "silero_stress" if self.profile.currentData() == "silero_cis" else "ruaccent"
        return mode

    def _mode(self) -> None:
        self._epoch += 1
        mode = self._effective()
        self.check_component.setVisible(self._embedded and mode == "ruaccent")
        self.install.setText(tr("Открыть каталог CIS Base", "Open CIS Base catalog") if mode == "silero_stress"
                             else tr("Установить или восстановить RUAccent", "Install or repair RUAccent") if mode == "ruaccent"
                             else tr("Установка не нужна", "No installation needed"))
        if not mode:
            self.state.setText(tr("Некорректная настройка", "Invalid setting"))
            self.install.setEnabled(False)
            return
        self.state.setText(tr("Выбранный обработчик: ", "Selected frontend: ") + tr(*LABELS[mode]))
        self.install.setEnabled(not self._busy and mode in ("silero_stress", "ruaccent"))
        if mode == "ruaccent":
            if self._initializing:
                self.state.setText(self.state.text() + tr(" · не проверен", " · not checked"))
                return
            self.state.setText(self.state.text() + tr(" · проверка локальных файлов…", " · checking local files…"))
            epoch = self._epoch
            def check() -> None:
                try:
                    from lindoma.tts.ruaccent_local import is_ready
                    ready = bool(is_ready())
                except Exception:
                    ready = False
                try:
                    self.checked.emit(epoch, ready)
                except RuntimeError:
                    pass  # The window was closed.
            threading.Thread(target=check, daemon=True).start()
        if mode == "silero_stress":
            self.state.setText(self.state.text() + tr(" · установка и статус в каталоге CIS Base", " · installation and status in the CIS Base catalog"))

    def _save(self) -> None:
        try:
            config.set_mode(self.profile.currentData(), self.mode.currentData())
        except (OSError, ValueError):
            self.status.setText(tr("Не удалось сохранить режим.", "Could not save this mode."))
        else:
            self.status.setText(tr("Режим сохранён.", "Mode saved."))

    def _save_words(self) -> None:
        if self.words.isReadOnly():
            return
        try:
            words = parse_dictionary(self.words.toPlainText())
            config.set_dictionary(words, previous=self._saved_words)
        except DictionaryLineError as exc:
            where = (tr("Строка {n}: ", "Line {n}: ").format(n=exc.line)
                     if exc.line is not None else "")
            detail = tr(*_DICTIONARY_PROBLEMS[exc.reason]).format(limit=config.MAX_DICTIONARY_ENTRIES)
            self.status.setText(tr("Не сохранено. ", "Not saved. ") + where + detail)
        except config.DictionaryChangedError:
            self.status.setText(tr("Словарь изменился. Скопируйте свои правки и откройте настройки заново.",
                                   "The saved dictionary changed. Copy your edits and reopen Settings."))
        except (ValueError, OSError):
            self.status.setText(tr("Не удалось записать словарь. Проверьте файл настроек.",
                                   "Could not write the dictionary. Check the settings file."))
        else:
            self._saved_words = words
            self.status.setText(tr("Словарь сохранён.", "Dictionary saved."))

    def _install(self) -> None:
        if self._effective() == "silero_stress":
            self.catalog_requested.emit()
            return
        self._install_ruaccent()

    def _checked(self, epoch: int, ready: bool) -> None:
        if epoch == self._epoch and self._effective() == "ruaccent":
            self.state.setText("RUAccent · " + (tr("локально готов", "locally ready") if ready else
                               tr("не готов, установите или восстановите", "not ready; install or repair")))

    def _install_ruaccent(self) -> None:
        if self._ruaccent_confirmation is not None:
            self._ruaccent_confirmation.raise_()
            self._ruaccent_confirmation.activateWindow()
            return
        if self._busy or self._effective() != "ruaccent":
            return
        from lindoma.core.privacy import offline_enabled
        if offline_enabled():
            self.status.setText(tr("Автономный режим: загрузка запрещена.", "Offline mode: downloads are blocked."))
            return
        box = settings_confirmation(self, tr("Установка RUAccent", "Install RUAccent"),
            tr("Скачать пословную модель RUAccent (0,8 МБ)? Контекстные омографы не различаются. Текст сообщений не отправляется. Для синтеза сеть не используется.",
               "Download the word-level RUAccent model (0.8 MB)? It does not disambiguate homographs in context. Chat text is not sent. Synthesis does not use the network."))
        self._ruaccent_confirmation = box
        box.finished.connect(self._confirm_ruaccent)
        box.show()

    def _confirm_ruaccent(self, result: int) -> None:
        self._ruaccent_confirmation = None
        if result != QMessageBox.StandardButton.Yes.value or self._busy or self._effective() != "ruaccent":
            return
        from lindoma.core.privacy import offline_enabled
        if offline_enabled():
            self.status.setText(tr("Автономный режим: загрузка запрещена.", "Offline mode: downloads are blocked."))
            return
        self._busy = True
        self._cancel.clear()
        self.cancel_install.setEnabled(True)
        self.cancel_install.show()
        self.install.setEnabled(False)
        self.status.setText(tr("Подготовка локального RUAccent…", "Preparing local RUAccent…"))
        def run() -> None:
            try:
                from lindoma.tts import ruaccent_local
                ruaccent_local.install(cancel_event=self._cancel)
                ok = bool(ruaccent_local.is_ready())
            except Exception:
                ok = False
            try:
                self.installed.emit(ok)
            except RuntimeError:
                pass
        threading.Thread(target=run, daemon=True).start()

    def _cancel_install(self) -> None:
        if self._busy:
            self._cancel.set()
            self.cancel_install.setEnabled(False)
            self.status.setText(tr("Отмена установки RUAccent…", "Cancelling RUAccent installation…"))

    def _installed(self, ready: bool) -> None:
        self._busy = False
        self.cancel_install.hide()
        self.status.setText(tr("RUAccent готов.", "RUAccent ready.") if ready else
                            tr("Установка RUAccent отменена.", "RUAccent installation cancelled.") if self._cancel.is_set() else
                            tr("RUAccent не установлен. Проверьте сеть и место на диске.", "RUAccent installation failed. Check connectivity and free space."))
        self._mode()
