"""Session chat hygiene controls. No chat, credentials or network access."""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar

from PyQt6.QtCore import pyqtSignal
from lindoma.core.text_limits import MAX_TEXT_LIMIT
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGroupBox, QScrollArea, QDoubleSpinBox, QFormLayout, QLabel, QLineEdit,
                             QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)
from lindoma.core.message_filters import (
    SWEAR_REPLACEMENT, FilterPolicyError, FilterSettings, MAX_FILTER_SECONDS, MAX_FILTER_WORD_LENGTH, MAX_FILTER_WORDS,
    load_filter_settings, save_filter_settings,
)
from lindoma.core.filter_presets import PRESETS
from lindoma.ui.i18n import tr
from lindoma.ui.number_stepper import add_number_row


_W = TypeVar("_W", bound=QWidget)


class ChatFilterSettingsPanel(QWidget):
    test_limit_saved = pyqtSignal(int)
    reloaded = pyqtSignal()

    def __init__(self, parent: QWidget | None=None, *, settings_path: Path | None=None,
                 embedded: bool=False) -> None:
        super().__init__(parent)
        self._path = settings_path
        self._embedded = embedded
        self.setProperty("role", "surface")
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(0, 0, 0, 0)
        self._build()

    def _build(self) -> None:
        outer = self._outer
        try:
            current = load_filter_settings(self._path, strict=True)
        except FilterPolicyError:
            self.status = QLabel(tr(
                "Фильтры не загружены. Исправьте или восстановите settings.json и нажмите «Перечитать». Исходный файл не изменён.",
                "Filters could not be loaded. Repair or restore settings.json, then select Reload. The original file has not been changed."))
            self.status.setWordWrap(True)
            outer.addWidget(self.status)
            retry = QPushButton(tr("Перечитать", "Reload"))
            retry.setObjectName("filterPolicyReload")
            retry.clicked.connect(self._retry)
            outer.addWidget(retry)
            return
        body = QWidget()
        if self._embedded:
            outer.addWidget(body)
        else:
            self.scroll = QScrollArea()
            self.scroll.setWidgetResizable(True)
            outer.addWidget(self.scroll, 1)
            self.scroll.setWidget(body)
        root = QVBoxLayout(body)
        if self._embedded:
            root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        def card(title: str, name: str) -> QVBoxLayout:
            frame = QFrame()
            frame.setObjectName(name)
            frame.setProperty("role", "card")
            content = QVBoxLayout(frame)
            content.setContentsMargins(10, 10, 10, 10)
            heading = QLabel(title)
            heading.setProperty("role", "heading")
            heading.setWordWrap(True)
            content.addWidget(heading)
            root.addWidget(frame)
            return content

        layout = card(tr("Ограничения", "Limits"), "chatLimitsCard")

        def note(text: str) -> QLabel:
            label = QLabel(text)
            label.setWordWrap(True)
            layout.addWidget(label)
            return label

        limits = QFormLayout()
        limits.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(limits)
        def chars(name: str, label: str, value: int) -> QSpinBox:
            box = QSpinBox()
            box.setObjectName(name)
            box.setAccessibleName(label)
            box.setRange(1, MAX_TEXT_LIMIT)
            box.setValue(value)
            add_number_row(limits, label, box)
            return box
        self.stream_limit = chars("streamTextLimit", tr("Трансляция, символов", "Live chat, characters"), current.stream_text_limit)
        self.test_limit = chars("testTextLimit", tr("Тестовый чат, символов", "Test chat, characters"), current.test_text_limit)
        note(tr("В эфире длинное сообщение проходит фильтр целиком, но озвучивается только начало. В тестовом чате черновик можно сократить перед отправкой.",
                "Live chat checks the full message, then reads up to the limit. In test chat, shorten a long draft before sending."))
        intro = QLabel(tr("По умолчанию после принятого сообщения следующие сообщения того же зрителя пропускаются 5 секунд. Поставьте 0, чтобы озвучивать их без паузы. Фильтры ссылок и слов работают отдельно.",
                          "By default, messages from the same viewer are skipped for 5 seconds after an accepted message. Set 0 for no cooldown. Link and word filters still apply."))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        def seconds(name: str, label: str, minimum: float, value: float) -> QDoubleSpinBox:
            box = QDoubleSpinBox()
            box.setDecimals(2)
            box.setRange(minimum, MAX_FILTER_SECONDS)
            box.setSingleStep(1)
            box.setValue(value)
            box.setObjectName(name)
            add_number_row(limits, label, box)
            return box

        self.cooldown = seconds("filterCooldown", tr("Пауза на зрителя (с)", "Per-viewer cooldown (s)"), 0, current.cooldown_seconds)
        self.cooldown.setSpecialValueText(tr("0 · выключено", "0 · off"))
        self.age = seconds("filterMaxAge", tr("Пропускать сообщения в очереди старше (с)", "Skip queued messages older than (s)"), 0, current.max_message_age_s)
        self.age.setSpecialValueText(tr("0 · без ограничения", "0 · no expiry"))
        self.cooldown.setToolTip(tr("При 5 с повторные сообщения одного зрителя за 5 секунд пропускаются. 0 — выключить.", "At 5 s, repeat messages from the same viewer within 5 seconds are skipped. 0 turns this off."))
        self.age.setToolTip(tr("0 — не удалять из-за возраста. Очередь остаётся ограниченной по размеру.", "0 disables age-based drops. Queue capacity remains bounded."))
        note(tr("При плотном чате возраст сообщения и пауза на зрителя могут пропускать реплики. "
                "Установите 0 в каждом поле, чтобы отключить соответствующее ограничение. "
                "При переполнении очереди старые сообщения всё равно удаляются.",
                "In busy chat, age and per-viewer cooldown can skip messages. Set either to 0 to disable that limit. "
                "When the bounded queue fills up, older messages are still removed."))

        layout = card(tr("Слова и ссылки", "Words and links"), "chatWordsAndLinksCard")
        note(tr("Наборы Lindoma для озвучки чата", "Lindoma speech filters for chat")).setProperty("role", "heading")
        note(tr("Источник: встроенные русские и английские выражения, подобранные для Lindoma. "
                "Это не официальные списки Twitch или YouTube и не защита от блокировки. "
                "Фильтры меняют только озвучку. В тестовом чате действуют личный список и все включённые наборы; в эфире — личный список и наборы выбранной платформы.",
                "Source: built-in Russian and English expressions curated for Lindoma. These are not "
                "official Twitch or YouTube lists and do not guarantee protection from bans. "
                "Filters affect speech only. Test Chat uses your words and all enabled lists; live chat uses your words and the lists for its platform."))
        self.preset_checks = {}
        self.platform_buttons = {}
        self._platform_ids = {}
        for platform, title in (("twitch", "Twitch"), ("youtube", "YouTube")):
            if self._embedded:
                group = QWidget()
                col = QVBoxLayout(group)
                col.setContentsMargins(0, 0, 0, 0)
                platform_heading = QLabel(title)
                platform_heading.setProperty("role", "heading")
                col.addWidget(platform_heading)
            else:
                group = QGroupBox(title)
                col = QVBoxLayout(group)
            self._platform_ids[platform] = []
            toggle = QPushButton()
            toggle.setObjectName("filterAll_" + platform)
            toggle.clicked.connect(lambda _, key=platform: self._toggle_platform(key))
            self.platform_buttons[platform] = toggle
            col.addWidget(toggle)
            for preset in PRESETS:
                if preset.platform != platform:
                    continue
                box = QCheckBox(tr(preset.label_ru, preset.label_en) + f" ({len(preset.terms)})")
                box.setObjectName("filterPreset_" + preset.id)
                box.setAccessibleName(title + ": " + box.text())
                box.setChecked(preset.id in current.preset_ids)
                self.preset_checks[preset.id] = box
                self._platform_ids[platform].append(preset.id)
                box.toggled.connect(self._sync_presets)
                col.addWidget(box)
            layout.addWidget(group)
        self._sync_presets()
        self.disguised_words = QCheckBox(tr("Проверять замаскированные слова", "Match disguised words"))
        self.disguised_words.setObjectName("filterDisguisedWords")
        self.disguised_words.setChecked(current.match_disguised_words)
        layout.addWidget(self.disguised_words)
        note(tr("Для выбранных целых слов от четырёх букв: точки между буквами и похожие буквы кириллицы и латиницы. Не все способы маскировки распознаются.",
                "For selected whole words of four or more letters: dots between letters and mixed Cyrillic/Latin lookalikes. Not all disguises are recognized."))
        self.extended_disguises = QCheckBox(tr("Разделители, цифры и повтор букв", "Separators, digits and repeated letters"))
        self.extended_disguises.setObjectName("filterExtendedDisguises")
        self.extended_disguises.setChecked(current.match_extended_disguises)
        layout.addWidget(self.extended_disguises)
        note(tr("Дополнительно: «м а я к», простые разделители и подмены цифрами. Отдельные буквы проверяются группой от четырёх; соседние одиночные буквы входят в ту же группу.",
                "Also check ‘m a r k e r’, simple separators and digit substitutions. Spaced letters are checked as a complete group of four or more letters, including neighboring single letters."))
        self.whole_script_disguises = QCheckBox(tr("Строго: другой алфавит целиком", "Strict: entire word in the other script"))
        self.whole_script_disguises.setObjectName("filterWholeScriptDisguises")
        self.whole_script_disguises.setChecked(current.match_whole_script_disguises)
        layout.addWidget(self.whole_script_disguises)
        note(tr("Может затронуть обычные русские или английские слова, совпавшие с выбранным правилом. Включайте только при необходимости; проверяйте в тестовом чате.",
                "May also match ordinary Russian or English words against selected rules. Enable only if needed; verify in Test Chat."))
        self.disguised_words.toggled.connect(self._sync_disguises)
        self._sync_disguises()
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(form)

        def field(name: str, label: str, widget: _W) -> _W:
            widget.setObjectName(name)
            widget.setAccessibleName(label)
            caption = QLabel(label)
            caption.setWordWrap(True)
            caption.setBuddy(widget)
            form.addRow(caption, widget)
            return widget

        def mode(name: str, label: str, replacement: str, selected: str) -> QComboBox:
            combo = QComboBox()
            combo.addItem(tr("Пропустить сообщение", "Skip message"), "skip")
            combo.addItem(replacement, "replace")
            combo.setCurrentIndex(max(0, combo.findData(selected)))
            return field(name, label, combo)

        self.links = mode("filterLinks", tr("Ссылки и email", "Links and email"), tr("Заменить на «ссылка»", "Replace with ‘ссылка’"), current.link_mode)
        self.swears = mode("filterSwears", tr("При совпадении в наборах или личном списке", "On a preset or personal list match"), tr("Заменить своей фразой", "Replace with a phrase"), current.swear_mode)
        self.replacement = field("filterSwearReplacement", tr("Фраза вместо совпадения", "Replacement phrase"), QLineEdit())
        self._saved_replacement = current.swear_replacement
        self.replacement.setText(current.swear_replacement)
        self.replacement.setPlaceholderText(tr("Введите фразу для озвучки", "Enter a phrase to speak"))
        self.replacement.setToolTip(tr("До 80 символов. По умолчанию ***: движок может не озвучить эти знаки. Для слышимой замены напишите фразу.",
                                       "Up to 80 characters. The default *** may not be spoken. Enter a phrase for an audible replacement."))
        phrase_hint = QLabel(tr("Напишите фразу, если замена должна прозвучать. Знаки *** могут не озвучиваться.", "Use words for an audible replacement. The *** symbols may be silent."))
        phrase_hint.setWordWrap(True)
        form.addRow(phrase_hint)
        self.replacement.setEnabled(self.swears.currentData() == "replace")
        self.swears.currentIndexChanged.connect(lambda _: self.replacement.setEnabled(self.swears.currentData() == "replace"))
        self.replacement.setMaxLength(81)  # Keep over-length drafts invalid; never save a silently truncated 80-character phrase.
        self.words = field("filterWords", tr("Личный список для обеих платформ", "Personal list for both platforms"), QPlainTextEdit())
        self.words.setPlaceholderText(tr("Одно слово или фраза на строку", "One word or phrase per line"))
        self.words.setPlainText("\n".join(current.swear_words))
        self.words.setMaximumHeight(110)
        self.personal_count = note("")
        self.words.textChanged.connect(self._manual_count)
        self._manual_count()
        note(tr("Личный список хранится в локальном профиле и не меняется при переключении наборов. "
                "Личные записи ищутся как фрагменты текста; встроенные наборы ищут целые слова и фразы.",
                "Your personal list is stored in the local profile and is unchanged when presets are toggled. "
                "Personal entries match substrings; built-in presets match whole words and phrases."))
        self.status = QLabel(tr("После сохранения: тестовый чат сразу, трансляция при следующем подключении.",
                                "Changes apply to test chat on save, and to live chat on the next connection."))
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self.save = QPushButton(tr("Сохранить фильтры", "Save filters"))
        self.save.setProperty("role", "accent")
        self.save.setAutoDefault(False)
        self.save.clicked.connect(self._save)
        outer.addWidget(self.save)

    def _retry(self) -> None:
        while self._outer.count():
            widget = self._outer.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self._build()
        self.reloaded.emit()

    def _toggle_platform(self, platform: str) -> None:
        members = self._platform_ids[platform]
        target = not all(self.preset_checks[key].isChecked() for key in members)
        for key in members:
            self.preset_checks[key].setChecked(target)

    def _sync_presets(self, *_: object) -> None:
        for platform, button in self.platform_buttons.items():
            keys = self._platform_ids[platform]
            selected = sum(self.preset_checks[k].isChecked() for k in keys)
            title = "Twitch" if platform == "twitch" else "YouTube"
            fully_enabled = bool(keys) and selected == len(keys)
            label = tr("Отключить набор {0}", "Disable {0} preset") if fully_enabled else tr("Включить весь набор {0}", "Enable full {0} preset")
            button.setText(label.format(title))
            button.setToolTip(tr("Выбрано категорий: {0}/{1}", "Categories selected: {0}/{1}").format(selected, len(keys)))

    def _sync_disguises(self, *_: object) -> None:
        enabled = self.disguised_words.isChecked()
        for box in (self.extended_disguises, self.whole_script_disguises):
            box.setEnabled(enabled)
            if not enabled:
                box.setChecked(False)

    def _manual_count(self) -> None:
        count = sum(bool(line.strip()) for line in self.words.toPlainText().splitlines())
        self.personal_count.setText(tr("Личных записей: {0}/{1}", "Personal entries: {0}/{1}").format(count, MAX_FILTER_WORDS))

    def _save(self) -> None:
        terms = [word.strip() for word in self.words.toPlainText().splitlines() if word.strip()]
        if len(terms) > MAX_FILTER_WORDS or any(len(w) > MAX_FILTER_WORD_LENGTH or not w.isprintable() for w in terms):
            self.status.setText(tr("Не сохранено: до {0} строк, до {1} печатных символов в каждой.", "Not saved: use at most {0} entries of up to {1} printable characters each.").format(MAX_FILTER_WORDS, MAX_FILTER_WORD_LENGTH))
            return
        try:
            replacement = self.replacement.text()
            if not replacement.strip() or len(replacement) > 80 or not replacement.isprintable():
                if self.swears.currentData() == "replace":
                    raise ValueError("invalid_replacement")
                # A disabled, unused field must never prevent saving Skip.
                replacement = self._saved_replacement or SWEAR_REPLACEMENT
            save_filter_settings(FilterSettings(stream_text_limit=self.stream_limit.value(), test_text_limit=self.test_limit.value(), cooldown_seconds=self.cooldown.value(), max_message_age_s=self.age.value(),
                                                link_mode=self.links.currentData(), swear_mode=self.swears.currentData(),
                                                swear_words=terms, swear_replacement=replacement, preset_ids=[key for key, box in self.preset_checks.items() if box.isChecked()],
                                                match_disguised_words=self.disguised_words.isChecked(),
                                                match_extended_disguises=self.extended_disguises.isChecked(),
                                                match_whole_script_disguises=self.whole_script_disguises.isChecked()), self._path)
        except FilterPolicyError:
            self.status.setText(tr("Не сохранено. Проверьте личный список и наборы в settings.json.",
                                   "Not saved. Check the personal rules and presets in settings.json."))
            return
        except ValueError:
            self.status.setText(tr("Не сохранено. Укажите непустую фразу до 80 символов без запрещённых совпадений и управляющих символов. Чтобы изменить её, выберите режим замены.",
                                   "Not saved. Use a nonempty phrase of up to 80 characters without blocked matches or control characters. Select replacement mode to edit it."))
            if self.replacement.isEnabled():
                self.replacement.setFocus()
            return
        except OSError:
            self.status.setText(tr("Не удалось сохранить фильтры. Проверьте доступ к файлу настроек.", "Could not save filters. Check access to the settings file."))
            return
        self.test_limit_saved.emit(self.test_limit.value())
        self._saved_replacement = replacement
        self.replacement.setText(replacement)
        self.status.setText(tr("Сохранено. Фильтры и лимит уже действуют в тестовом чате. Для трансляции переподключитесь к чату.", "Saved. Test Chat now uses these filters and this limit. Reconnect live chat to apply its settings."))
