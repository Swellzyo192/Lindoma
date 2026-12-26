"""Session chat hygiene controls. No chat, credentials or network access."""

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from lindoma.core.filter_presets import PRESETS
from lindoma.core.message_filters import (
    MAX_FILTER_SECONDS,
    MAX_FILTER_WORD_LENGTH,
    MAX_FILTER_WORDS,
    SWEAR_REPLACEMENT,
    FilterSettings,
    load_filter_settings,
    save_filter_settings,
)
from lindoma.core.text_limits import MAX_TEXT_LIMIT
from lindoma.ui.i18n import tr


class ChatFilterSettingsPanel(QScrollArea):
    test_limit_saved = pyqtSignal(int)

    def __init__(self, parent=None, *, settings_path=None):
        super().__init__(parent)
        self._path = settings_path
        current = load_filter_settings(settings_path)
        self.setWidgetResizable(True)
        body = QWidget()
        self.setWidget(body)
        layout = QVBoxLayout(body)

        def note(text):
            label = QLabel(text)
            label.setWordWrap(True)
            layout.addWidget(label)
            return label

        note(tr("Длина сообщений", "Message length")).setProperty("role", "heading")
        limits = QFormLayout()
        limits.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(limits)

        def chars(name, label, value):
            box = QSpinBox()
            box.setObjectName(name)
            box.setAccessibleName(label)
            box.setRange(1, MAX_TEXT_LIMIT)
            box.setValue(value)
            caption = QLabel(label)
            caption.setWordWrap(True)
            caption.setBuddy(box)
            limits.addRow(caption, box)
            return box

        self.stream_limit = chars(
            "streamTextLimit",
            tr("Трансляция: символов на сообщение", "Live chat: characters per message"),
            current.stream_text_limit,
        )
        self.test_limit = chars(
            "testTextLimit",
            tr("Тестовый чат: символов на фразу", "Test chat: characters per phrase"),
            current.test_text_limit,
        )
        note(
            tr(
                "В трансляции озвучивается начало длинной реплики после проверки фильтров. Сохраните настройки и перезапустите прослушивание. В тестовом чате лимит применяется сразу после сохранения; длинный черновик можно сократить вручную.",
                "Live chat reads the beginning of a long message after filtering. Save and restart listening. The test chat limit changes on save; shorten an over-limit draft before sending it.",
            )
        )
        note(tr("Наборы Lindoma для озвучки чата", "Lindoma speech filters for chat")).setProperty(
            "role", "heading"
        )
        note(
            tr(
                "Источник: встроенные русские и английские выражения, подобранные для Lindoma. "
                "Это не официальные списки Twitch или YouTube и не защита от блокировки. "
                "Фильтры меняют только озвучку: они не удаляют сообщения и не модерируют канал.",
                "Source: built-in Russian and English expressions curated for Lindoma. These are not "
                "official Twitch or YouTube lists and do not guarantee protection from bans. "
                "Filters affect speech only; they do not delete messages or moderate your channel.",
            )
        )
        self.preset_checks = {}
        self.platform_buttons = {}
        self._platform_ids = {}
        for platform, title in (("twitch", "Twitch"), ("youtube", "YouTube")):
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
                box.setChecked(preset.id in current.preset_ids)
                self.preset_checks[preset.id] = box
                self._platform_ids[platform].append(preset.id)
                box.toggled.connect(self._sync_presets)
                col.addWidget(box)
            layout.addWidget(group)
        self._sync_presets()
        note(
            tr(
                "Каждый набор работает только для выбранной платформы. Сохраните изменения перед следующим запуском чтения чата.",
                "Each preset applies only to its platform. Save changes before the next chat listening session.",
            )
        )
        intro = QLabel(
            tr(
                "По умолчанию после принятого сообщения следующие сообщения того же зрителя пропускаются 5 секунд. Поставьте 0, чтобы озвучивать их без паузы. Фильтры ссылок и слов работают отдельно.",
                "By default, messages from the same viewer are skipped for 5 seconds after an accepted message. Set 0 for no cooldown. Link and word filters still apply.",
            )
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(form)

        def field(name, label, widget):
            widget.setObjectName(name)
            widget.setAccessibleName(label)
            caption = QLabel(label)
            caption.setWordWrap(True)
            caption.setBuddy(widget)
            form.addRow(caption, widget)
            return widget

        def seconds(name, label, minimum, value):
            box = QDoubleSpinBox()
            box.setDecimals(2)
            box.setRange(minimum, MAX_FILTER_SECONDS)
            box.setSingleStep(1)
            box.setValue(value)
            return field(name, label, box)

        self.cooldown = seconds(
            "filterCooldown",
            tr("Пауза на зрителя (с)", "Per-viewer cooldown (s)"),
            0,
            current.cooldown_seconds,
        )
        self.cooldown.setSpecialValueText(tr("0 · выключено", "0 · off"))
        self.age = seconds(
            "filterMaxAge",
            tr("Пропускать сообщения в очереди старше (с)", "Skip queued messages older than (s)"),
            0,
            current.max_message_age_s,
        )
        self.age.setSpecialValueText(tr("0 · без ограничения", "0 · no expiry"))
        self.cooldown.setToolTip(
            tr(
                "При 5 с повторные сообщения одного зрителя за 5 секунд пропускаются. 0 — выключить.",
                "At 5 s, repeat messages from the same viewer within 5 seconds are skipped. 0 turns this off.",
            )
        )
        self.age.setToolTip(
            tr(
                "0 — не удалять из-за возраста. Очередь остаётся ограниченной по размеру.",
                "0 disables age-based drops. Queue capacity remains bounded.",
            )
        )
        note(
            tr(
                "При плотном чате возраст сообщения и пауза на зрителя могут пропускать реплики. "
                "Установите 0 в каждом поле, чтобы отключить соответствующее ограничение. "
                "При переполнении очереди старые сообщения всё равно удаляются.",
                "In busy chat, age and per-viewer cooldown can skip messages. Set either to 0 to disable that limit. "
                "When the bounded queue fills up, older messages are still removed.",
            )
        )

        def mode(name, label, replacement, selected):
            combo = QComboBox()
            combo.addItem(tr("Пропустить сообщение", "Skip message"), "skip")
            combo.addItem(replacement, "replace")
            combo.setCurrentIndex(max(0, combo.findData(selected)))
            return field(name, label, combo)

        self.links = mode(
            "filterLinks",
            tr("Ссылки", "Links"),
            tr("Заменить на «ссылка»", "Replace with ‘ссылка’"),
            current.link_mode,
        )
        self.swears = mode(
            "filterSwears",
            tr("При совпадении в наборах или личном списке", "On a preset or personal list match"),
            tr("Заменить своей фразой", "Replace with a phrase"),
            current.swear_mode,
        )
        self.replacement = field(
            "filterSwearReplacement",
            tr("Фраза вместо совпадения", "Replacement phrase"),
            QLineEdit(),
        )
        self._saved_replacement = current.swear_replacement
        self.replacement.setText(current.swear_replacement)
        self.replacement.setPlaceholderText(
            tr("Например: слово скрыто фильтром", "Example: word hidden by filter")
        )
        self.replacement.setToolTip(
            tr(
                "До 80 символов. По умолчанию ***: движок может не озвучить эти знаки. Для слышимой замены напишите фразу.",
                "Up to 80 characters. The default *** may not be spoken. Enter a phrase for an audible replacement.",
            )
        )
        phrase_hint = QLabel(
            tr(
                "Чтобы замена прозвучала вслух, напишите, например: «слово скрыто фильтром». Прежняя замена *** может не произноситься.",
                "For an audible replacement, enter a phrase such as ‘word hidden by filter’. The original *** may be silent.",
            )
        )
        phrase_hint.setWordWrap(True)
        form.addRow(phrase_hint)
        self.replacement.setEnabled(self.swears.currentData() == "replace")
        self.swears.currentIndexChanged.connect(
            lambda _: self.replacement.setEnabled(self.swears.currentData() == "replace")
        )
        self.replacement.setMaxLength(
            81
        )  # Keep over-length drafts invalid; never save a silently truncated 80-character phrase.
        self.words = field(
            "filterWords",
            tr("Личный список для обеих платформ", "Personal list for both platforms"),
            QPlainTextEdit(),
        )
        self.words.setPlaceholderText(
            tr("Одно слово или фраза на строку", "One word or phrase per line")
        )
        self.words.setPlainText("\n".join(current.swear_words))
        self.words.setMaximumHeight(110)
        self.personal_count = note("")
        self.words.textChanged.connect(self._manual_count)
        self._manual_count()
        note(
            tr(
                "Личный список хранится в локальном профиле и не меняется при переключении наборов. "
                "Личные записи ищутся как фрагменты текста; встроенные наборы ищут целые слова и фразы.",
                "Your personal list is stored in the local profile and is unchanged when presets are toggled. "
                "Personal entries match substrings; built-in presets match whole words and phrases.",
            )
        )
        self.status = QLabel(
            tr(
                "Изменения вступят в силу при следующем запуске прослушивания чата.",
                "Changes apply the next time chat listening starts.",
            )
        )
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.save = QPushButton(tr("Сохранить фильтры", "Save filters"))
        self.save.clicked.connect(self._save)
        layout.addWidget(self.save)

    def _toggle_platform(self, platform):
        members = self._platform_ids[platform]
        target = not all(self.preset_checks[key].isChecked() for key in members)
        for key in members:
            self.preset_checks[key].setChecked(target)

    def _sync_presets(self, *_):
        for platform, button in self.platform_buttons.items():
            keys = self._platform_ids[platform]
            selected = sum(self.preset_checks[k].isChecked() for k in keys)
            title = "Twitch" if platform == "twitch" else "YouTube"
            fully_enabled = bool(keys) and selected == len(keys)
            label = (
                tr("Отключить набор {0}", "Disable {0} preset")
                if fully_enabled
                else tr("Включить весь набор {0}", "Enable full {0} preset")
            )
            button.setText(label.format(title))
            button.setToolTip(
                tr("Выбрано категорий: {0}/{1}", "Categories selected: {0}/{1}").format(
                    selected, len(keys)
                )
            )

    def _manual_count(self):
        count = sum(bool(line.strip()) for line in self.words.toPlainText().splitlines())
        self.personal_count.setText(
            tr("Личных записей: {0}/{1}", "Personal entries: {0}/{1}").format(
                count, MAX_FILTER_WORDS
            )
        )

    def _save(self):
        terms = [word.strip() for word in self.words.toPlainText().splitlines() if word.strip()]
        if len(terms) > MAX_FILTER_WORDS or any(
            len(w) > MAX_FILTER_WORD_LENGTH or not w.isprintable() for w in terms
        ):
            self.status.setText(
                tr(
                    "Не сохранено: до 128 строк, до 64 печатных символов в каждой.",
                    "Not saved: use at most 128 entries of up to 64 printable characters each.",
                )
            )
            return
        try:
            replacement = self.replacement.text()
            if not replacement.strip() or len(replacement) > 80 or not replacement.isprintable():
                if self.swears.currentData() == "replace":
                    raise ValueError("invalid_replacement")
                # A disabled, unused field must never prevent saving Skip.
                replacement = self._saved_replacement or SWEAR_REPLACEMENT
            save_filter_settings(
                FilterSettings(
                    stream_text_limit=self.stream_limit.value(),
                    test_text_limit=self.test_limit.value(),
                    cooldown_seconds=self.cooldown.value(),
                    max_message_age_s=self.age.value(),
                    link_mode=self.links.currentData(),
                    swear_mode=self.swears.currentData(),
                    swear_words=terms,
                    swear_replacement=replacement,
                    preset_ids=[key for key, box in self.preset_checks.items() if box.isChecked()],
                ),
                self._path,
            )
        except ValueError:
            self.status.setText(
                tr(
                    "Не сохранено. Укажите непустую фразу до 80 символов без запрещённых совпадений и управляющих символов. Чтобы изменить её, выберите режим замены.",
                    "Not saved. Use a nonempty phrase of up to 80 characters without blocked matches or control characters. Select replacement mode to edit it.",
                )
            )
            if self.replacement.isEnabled():
                self.replacement.setFocus()
            return
        except OSError:
            self.status.setText(
                tr(
                    "Не удалось сохранить фильтры. Проверьте доступ к файлу настроек.",
                    "Could not save filters. Check access to the settings file.",
                )
            )
            return
        self.test_limit_saved.emit(self.test_limit.value())
        self._saved_replacement = replacement
        self.replacement.setText(replacement)
        self.status.setText(
            tr(
                "Сохранено. Фильтры применятся при следующем запуске прослушивания чата.",
                "Saved. Filters apply the next time chat listening starts.",
            )
        )
