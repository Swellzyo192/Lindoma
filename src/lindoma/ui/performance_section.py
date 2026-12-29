"""The settings section with the pace of the speech."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFormLayout,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from lindoma.core.queue_settings import (
    MAX_GROUP_WINDOW,
    MAX_PAUSE_S,
    MAX_QUEUE_SIZE,
    MIN_GROUP_WINDOW,
    QueueSettings,
    load_queue_settings,
    save_queue_settings,
)
from lindoma.ui.cards import Card, caption, label
from lindoma.ui.i18n import tr
from lindoma.ui.settings_search import search_terms
from lindoma.ui.style_state import set_style_state


class PerformanceSection(QWidget):
    """Edits the queue options; a running session keeps the ones it started with."""

    def __init__(self) -> None:
        super().__init__()
        saved = load_queue_settings()
        self.pause = QDoubleSpinBox()
        self.pause.setDecimals(1)
        self.pause.setSingleStep(0.1)
        self.pause.setRange(0, MAX_PAUSE_S)
        self.pause.setSpecialValueText(tr("нет", "none"))
        self.pause.setValue(saved.pause_s)
        self.size_limit = QSpinBox()
        self.size_limit.setRange(1, MAX_QUEUE_SIZE)
        self.size_limit.setValue(saved.size)
        self.prepare_ahead = QCheckBox(tr("Готовить речь заранее", "Prepare speech ahead"))
        self.prepare_ahead.setChecked(saved.prepare_ahead)
        self.group_duplicates = QCheckBox(tr("Объединять повторы", "Group duplicates"))
        self.group_duplicates.setChecked(saved.group_duplicates)
        self.group_window = QSpinBox()
        self.group_window.setRange(MIN_GROUP_WINDOW, MAX_GROUP_WINDOW)
        self.group_window.setValue(saved.group_window_s)
        self.group_window.setEnabled(saved.group_duplicates)
        search_terms(self.pause, "пауза между сообщениями задержка pause delay between messages")
        search_terms(self.size_limit, "размер очереди лимит сообщений queue capacity size backlog")
        search_terms(self.prepare_ahead, "буфер подготовка заранее prefetch prepare ahead")
        search_terms(self.group_duplicates, "одинаковые сообщения repeated duplicate messages")
        self.group_duplicates.toggled.connect(self.group_window.setEnabled)
        self.save_button = QPushButton(tr("Сохранить", "Save"))
        self.save_button.setProperty("role", "accent")
        self.save_button.clicked.connect(self.save)
        self._default_note = tr(
            "Действует со следующего запуска озвучки.", "Applied on the next start of speech."
        )
        self.status = label(self._default_note, "muted")
        layout = QVBoxLayout(self)
        layout.addWidget(self._queue_card())
        layout.addWidget(self.save_button)
        layout.addWidget(self.status)
        layout.addStretch()
        self._saved = self._draft()

    def _queue_card(self) -> Card:
        card = Card(tr("Очередь сообщений", "Message queue"))
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        rows: tuple[tuple[str, QWidget], ...] = (
            (tr("Пауза между сообщениями, с", "Pause between messages, s"), self.pause),
            (tr("Сообщений в очереди", "Messages in the queue"), self.size_limit),
        )
        for text, editor in rows:
            form.addRow(caption(text, editor), editor)
        full = tr(
            "Когда очередь заполнена, новое сообщение вытесняет самое старое.",
            "When the queue is full, a new message replaces the oldest one.",
        )
        ahead = tr(
            "Следующее сообщение готовится, пока звучит текущее, и начинается без ожидания. "
            "Выключите, если игра в это время теряет кадры.",
            "The next message is prepared while the current one plays and starts without a wait. "
            "Turn it off if the game drops frames meanwhile.",
        )
        card.body.addLayout(form)
        card.body.addWidget(label(full, "muted"))
        card.body.addWidget(self.prepare_ahead)
        card.body.addWidget(label(ahead, "muted"))
        card.body.addWidget(self.group_duplicates)
        card.body.addWidget(
            label(
                tr(
                    "Одинаковые сообщения разных зрителей в очереди прозвучат один раз.",
                    "Identical messages waiting in the queue from different viewers play once.",
                ),
                "muted",
            )
        )
        group_form = QFormLayout()
        group_form.addRow(
            caption(tr("Окно объединения, с", "Grouping window, s"), self.group_window),
            self.group_window,
        )
        card.body.addLayout(group_form)
        return card

    def _draft(self) -> QueueSettings:
        return QueueSettings(
            pause_s=self.pause.value(),
            prepare_ahead=self.prepare_ahead.isChecked(),
            size=self.size_limit.value(),
            group_duplicates=self.group_duplicates.isChecked(),
            group_window_s=self.group_window.value(),
        )

    def has_unsaved_changes(self) -> bool:
        return self._draft() != self._saved

    def discard_changes(self) -> None:
        self.pause.setValue(self._saved.pause_s)
        self.size_limit.setValue(self._saved.size)
        self.prepare_ahead.setChecked(self._saved.prepare_ahead)
        self.group_duplicates.setChecked(self._saved.group_duplicates)
        self.group_window.setValue(self._saved.group_window_s)
        self.group_window.setEnabled(self._saved.group_duplicates)
        set_style_state(self.status, "role", "muted")
        self.status.setText(self._default_note)

    def save(self) -> bool:
        settings = self._draft()
        ok = False
        role = "success"
        text = tr(
            "Сохранено. Действует со следующего запуска озвучки.",
            "Saved. Applied on the next start of speech.",
        )
        try:
            save_queue_settings(settings)
        except OSError:
            role = "error"
            text = tr(
                "Не удалось сохранить. Проверьте файл настроек.",
                "Could not save. Check the settings file.",
            )
        else:
            self._saved = settings
            ok = True
        set_style_state(self.status, "role", role)
        self.status.setText(text)
        return ok
